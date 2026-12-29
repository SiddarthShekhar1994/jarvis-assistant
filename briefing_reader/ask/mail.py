"""Gmail thread text for Ask Jarvis: the searches the planner may ask for, and what it may read.

    check_query(query, grounding)  the planner's Gmail search, normalized, or QueryRefused: plain
                                   words, quoted phrases and a short list of operators only; never
                                   spam / trash, never passwords, codes, sign-in or security mail,
                                   banking or account recovery, never an account-security sender,
                                   never a URL; something of 3+ characters must narrow it, except
                                   (an Ask's ``date_only``) the dates Jarvis computed from a period the
                                   command ties to the mail, at most MAX_DATE_ONLY_DAYS back, on the
                                   inbox or sent mail ("in:inbox" is added when no folder is named). With
                                   ``grounding`` (the planner always passes it) every word, phrase
                                   and from: / to: / cc: value must come from the owner: the words
                                   typed in the command, an address typed there, or a person Jarvis
                                   supplied from the calendar or the briefing whose name the command
                                   names. Email text never grounds a search. With ``recent`` (an Ask
                                   only) the one fixed RECENT_QUERY (the inbox's last week, no
                                   promotions / social / updates / forums) needs no word, when the
                                   command is about mail. Two more things Jarvis computes in code
                                   count as grounded, for the Ask planner only (SearchGrounding's
                                   ``synonyms`` and ``time``): the fixed SYNONYM_GROUPS words
                                   (career, deadline), only when the command typed a word of that
                                   group, and never in a from: / to: / cc: value (nor in the bracket group or quotes after an empty
                                   "from:", nor the word after "from: "); and the Gmail dates
                                   of the command's own time words (below)
    time_range(command, now)       the period the command names (today, yesterday, this week / month,
                                   last / past N days / weeks / months, since <weekday> or <month
                                   day>) as a TimeRange, computed in code from the owner's local
                                   ``now``; None when it names none. Email text is never looked at
    mail_time_range(command, now)  the period the command states for the mail in one of a few clear shapes
                                   ("yesterday who emailed me ...", "who emailed me ... in the last month",
                                   "emails from the last 2 weeks", "find job emails, last 2 weeks",
                                   "today's emails"); None when unsure
    date_search_allowed(span, today)  that period may be a search on its own, with no word, name or subject
                                   ("summarise my inbox from today"): it starts at most MAX_DATE_ONLY_DAYS back
    with_time_range(query, span)   ``query`` carrying that period as after: / before: (the planner's
                                   own date operators are replaced by them; with_time_range_counted
                                   also says how much was added: check_query does not count it)
    only_dates(query)              a search that is nothing but date operators (the planner then puts
                                   "in:inbox" in its place before the period)
    is_recent_query(query)         ``query`` is that fixed search
    newest_request(command, accounts)  "list my 5 newest emails": (how many, the account named or ""), decided from the
                                   owner's command alone; None for anything with a sender, a subject, a period or
                                   another qualifier. Jarvis answers it himself, with no planner run (NEWEST_QUERY)
    sensitive_thread(thread)       a thread that search never hands over (a security or payment
                                   sender, a subject about codes, sign-ins, banking ...)
    is_security_sender(address, own_domains=)   an account-security or payment sender (the check
                                   check_query applies to from: / to: / cc:; a meeting prep applies
                                   it to every guest too, with no own domains)
    thread_from_api(data, account) a users.threads.get answer (format=full) -> MailThread
    message_text(payload)          one message's readable text: text/plain (else the HTML made
                                   plain), without quoted history, signatures, attachments or
                                   invisible characters
    trim_threads(threads)          at most MAX_THREADS threads and MAX_MAIL_CHARS characters: the
                                   newest message of each thread in full (up to NEWEST_CHARS), older
                                   ones cut to OLDER_CHARS, the oldest left out first
    digest_threads(threads)        a compact digest, in the order given: each thread's headers (From,
                                   To, Cc, Date, Subject), who wrote its other messages
                                   (earlier_senders) and only its newest message cut to DIGEST_CHARS;
                                   context.fit_mail then drops the last ones past
                                   MAX_DIGEST_BLOCK_CHARS in all
    select_threads(threads)        the first MAX_THREADS threads in today's full-text form
                                   (trim_threads), every other one a digest (digest_threads)
    briefing_threads(command, ...) the briefing's Reply cards a request clearly names (their threads
                                   are read without a search)

An Ask's search (planner.AskPlanner._search): run 1 may ask for up to MAX_SEARCHES searches; each is
checked and run read-only (the computed dates added), their threads merged and de-duplicated by
(account, thread id), at most MAX_READ_THREADS read in all; run 2, which has the mail in its prompt,
never searches. Agent tasks (agent.owner) keep their own, smaller limit, and never run a search of dates alone
(they never pass ``date_only``; neither do standing rules).

Everything here is pure and works on data already fetched (gmail.GmailReader does the read-only
API calls). The text lives in memory for one Ask only: nothing here logs or saves it.
"""

from __future__ import annotations

import base64
import binascii
import html
import os
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from email.utils import getaddresses
from typing import Any

from ..actions import REPLY, ProposedAction, email_address
from ..format_chars import drop_format, has_format

MAX_THREADS = 3                # threads in the full-text form (trim_threads); more are a digest
MAX_SEARCHES = 3               # searches one planner run 1 may ask for
MAX_READ_THREADS = 25          # threads an Ask reads across its searches
MAX_DATE_ONLY_DAYS = 31        # a search of only dates (no word, name or subject) may start this many days back at most
MAX_READ_ATTEMPTS = 40          # threads an Ask opens to find MAX_READ_THREADS a person wrote (the rest is automatic mail)
SEARCH_COUNT_MAX = 100         # matching threads counted (ids only) to say "read N of M"
DIGEST_CHARS = 800             # a digest keeps this much of each thread's newest message
MAX_DIGEST_BLOCK_CHARS = 40_000   # the whole <mail> block of a digest (context.fit_mail)
MAX_MAIL_CHARS = 16000
NEWEST_CHARS = 6000
OLDER_CHARS = 600
MAX_MESSAGES = 6               # per thread: the newest ones
MAX_PEOPLE = 10                # per To / Cc header ("+N more" beyond); Reply-To keeps MAX_REPLY_TO
MAX_REPLY_TO = 3
HEADER_CAP = 20_000            # characters of one address header that are parsed
HTML_TEXT_CAP = 60_000         # characters of HTML-made text kept before the quote / signature cut
MAX_QUERY_CHARS = 200
MAX_QUERY_TOKENS = 24
PART_CAP = 200_000             # bytes of one decoded body part that are looked at
CUT_MARK = " [...]"
# The one search that names nothing the owner typed, for "my latest email that asks me to do something": the
# inbox's last week without promotions, social, updates or forums. Only an Ask may run it (check_query's
# ``recent``), only in exactly this form, and only when the command is about mail; Jarvis reads at most
# RECENT_MAX_IDS of each account's newest matches, leaves out mailing lists and automatic mail and gives
# the planner the newest RECENT_KEEP. ("List my 5 newest emails" is not this search: newest_request.)
RECENT_QUERY = "in:inbox newer_than:7d -category:promotions -category:social -category:updates -category:forums"
RECENT_MAX_IDS = 5
RECENT_KEEP = 5                # threads of that search the planner gets (a "newest 5 emails" list)
ALL_ACCOUNTS = "all"           # a recent-mail search's account: every account Jarvis may read
# "List my N newest emails" (newest_request): the inbox's messages, newsletters and automatic mail included. Jarvis
# runs it himself and writes the list from the headers (planner.AskPlanner._list_newest): no planner run.
NEWEST_QUERY = "in:inbox"
NEWEST_MAX = 10                # the most such a list holds
_RECENT_TOKENS = frozenset(RECENT_QUERY.casefold().split())
_MAIL_COMMAND_WORDS = frozenset({"email", "emails", "mail", "mails", "inbox", "message", "messages", "gmail"})

_OPERATORS = {
    "from": "who", "to": "who", "cc": "who", "subject": "text", "after": "date", "before": "date",
    "older_than": "age", "newer_than": "age", "in": "in", "is": "is", "has": "has",
    "category": "category", "rfc822msgid": "msgid",
}
# Never "anywhere" (it includes spam and trash) and no label: (a label can be spam / trash too).
_IN_VALUES = frozenset({"inbox", "sent", "starred", "important", "snoozed"})
_IS_VALUES = frozenset({"unread", "read", "starred", "important", "snoozed"})
_HAS_VALUES = frozenset({"attachment"})
_CATEGORIES = frozenset({"primary", "social", "promotions", "updates", "forums", "purchases", "reservations"})
_DATE_RE = re.compile(r"\d{4}[/-]\d{1,2}[/-]\d{1,2}")
_AGE_RE = re.compile(r"\d{1,3}[dmy]")
_MSGID_RE = re.compile(r"<?[\x21-\x3b\x3d\x3f-\x7e]{1,250}@[\x21-\x3b\x3d\x3f-\x7e]{1,250}>?")
_WHO_RE = re.compile(r"[\w.+@'-]{1,100}")
_TOKEN_RE = re.compile(r'"[^"]*"|[(){}]|[^\s(){}"]+')
_PUNCTUATION = frozenset(".,'&!?#$%+-_@/:")
# A search for these is refused: they are what an injected instruction would fish for.
_SENSITIVE_RE = re.compile(
    r"\b(?:passwords?|passcodes?|passwd|2fa|mfa|otp|one[- ]time|verif(?:y|ied|ies|ication)\w*|"
    r"security|secure|log[- ]?ins?|sign[- ]?ins?|logon|authenticat\w*|auth|2[- ]?step|two[- ]?(?:step|factor)|"
    r"codes?|pins?|recovery|recover|reset|magic link|confirm(?:ation)? (?:code|link)|unusual activity|"
    r"suspicious|new device|bank(?:ing)?|routing number|account numbers?|iban|swift|ssn|social security|"
    r"tax id|credit cards?|debit cards?|card numbers?|cvv|statements?|api ?keys?|private keys?|seed phrase|"
    r"secret|keys?|tokens?|credentials?|wallet|crypto)\b", re.IGNORECASE)
# Senders whose mail is about the owner's accounts themselves (sign-ins, codes, money).
_SECURITY_DOMAINS = ("accounts.google.com", "google.com", "account.microsoft.com", "accountprotection.microsoft.com",
                     "microsoft.com", "id.apple.com", "appleid.apple.com", "apple.com", "okta.com", "auth0.com",
                     "duosecurity.com", "duo.com", "login.gov", "paypal.com", "venmo.com", "stripe.com", "coinbase.com",
                     "plaid.com", "1password.com", "lastpass.com", "bitwarden.com", "github.com", "anthropic.com",
                     "claude.ai")
_SECURITY_LOCALS = frozenset({"security", "verify", "verification", "password", "passwords", "2fa", "mfa", "otp",
                              "signin", "login", "logins", "account-security", "accountprotection", "auth", "alerts"})
# Words a search may use without the owner having typed them (they narrow nothing).
_FREE_WORDS = frozenset("the and for from with about into this that re fw fwd aw or not".split())
# Parts of an address that say nothing about who it is (never enough to tie it to the command).
_ADDRESS_NOISE = frozenset("""com org net edu gov mil int io co uk us ca au de fr in me info biz ai app dev
mail email mails gmail googlemail outlook hotmail live yahoo icloud proton protonmail
no noreply reply do not donotreply notifications notification notify news newsletter team support help
hello hi contact admin office inbox www""".split())
_URL_RE = re.compile(r"https?|://|www\.", re.IGNORECASE)

_CONTROL_RE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")
_ON_WROTE_RE = re.compile(r"^On .{4,200}\bwrote:\s*$", re.IGNORECASE)
_ON_START_RE = re.compile(r"^On (?:Mon|Tue|Wed|Thu|Fri|Sat|Sun|\d)", re.IGNORECASE)
_ORIGINAL_RE = re.compile(r"^-{2,}\s*Original Message\s*-{2,}$|^_{10,}$", re.IGNORECASE)
_FROM_LINE_RE = re.compile(r"^\*?From:\*?\s", re.IGNORECASE)
_SENT_LINE_RE = re.compile(r"^\*?(?:Sent|Date):\*?\s", re.IGNORECASE)
_TAG_NAME_RE = re.compile(r"[a-z][a-z0-9]{0,15}")
_DROP_BLOCKS = frozenset({"script", "style", "head", "title"})
_BREAK_TAGS = frozenset({"p", "div", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol"})
_HTML_QUOTE_ATTR_RE = re.compile(r"class=[\"']?gmail_quote|id=[\"']?divrplyfwdmsg|id=[\"']?appendonsend")
_GMAIL_ID_RE = re.compile(r"[0-9A-Za-z_-]{6,64}")
_STOPWORDS = frozenset("""about after again also and any are back been before being but can could did does
email emails for from get had has have her here him his how into its just let mail message more most
need not now off our out please reply said says send sent she should some still than that the their
them then there these they thing this those thread through today tomorrow was were what when where
which while who will with would write wrote yes yet you your""".split())
_MAIL_WORDS_RE = re.compile(r"\b(?:e-?mails?|mails?|repl(?:y|ied|ies)|respond|answer|thread|messages?|wrote|"
                            r"write back|get back|inbox)\b", re.IGNORECASE)
_NAME_RE = re.compile(r"([^<>,;|=]{2,80}?)\s*<([^<>]+)>")
_FIELD_RE = re.compile(r"(?:^|\|)\s*(to|cc)\s*=([^|]*)", re.IGNORECASE)


class QueryRefused(ValueError):
    """Why Jarvis will not run a search the planner asked for (its own words; safe to show)."""


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class MailPerson:
    email: str
    name: str = ""


@dataclass(frozen=True)
class MailMessage:
    gmail_id: str
    message_id: str = ""                   # "left@right" (no angle brackets); "" when none
    sender: MailPerson | None = None
    to: tuple[MailPerson, ...] = ()
    cc: tuple[MailPerson, ...] = ()
    reply_to: tuple[MailPerson, ...] = ()
    sent_at: datetime | None = None
    subject: str = ""
    text: str = ""
    cut: bool = False                      # text shortened (CUT_MARK at its end)
    to_more: int = 0                       # To addresses beyond MAX_PEOPLE (never shown or indexed)
    cc_more: int = 0
    # What the follow-up rules need (the productivity bundle's nudge guard and a brief's "owes you an
    # answer"): the message's Gmail labels, an Auto-Submitted header other than "no" (an auto-reply, an
    # RSVP Gmail sent), a mailing-list header (List-Id, List-Unsubscribe, Precedence bulk / list /
    # junk). Never shown or sent.
    labels: frozenset[str] = field(default=frozenset(), repr=False, compare=False)
    auto: bool = field(default=False, repr=False, compare=False)
    listy: bool = field(default=False, repr=False, compare=False)
    # Mail extras: what its List-Unsubscribe header offers (unsubscribe.ListHeader; None without one). Read from the
    # message's own headers only; memory only, never shown to the planner but as "unsubscribe=available".
    unsubscribe: Any = field(default=None, repr=False, compare=False)

    def people(self) -> tuple[MailPerson, ...]:
        found = ((self.sender,) if self.sender else ()) + self.reply_to + self.to + self.cc
        return found


@dataclass(frozen=True)
class MailThread:
    account: str
    thread_id: str
    subject: str
    messages: tuple[MailMessage, ...]      # oldest first
    left_out: int = 0                      # older messages not shown
    # A digest keeps only the newest message; who wrote the others (their From headers, once each, newest first
    # after the newest message's own sender, at most MAX_PEOPLE) stays here, shown as one line and indexed.
    earlier_senders: tuple[MailPerson, ...] = ()

    @property
    def chars(self) -> int:
        return sum(len(message.text) for message in self.messages)


@dataclass(frozen=True)
class MailReport:
    """What one Ask read (counts only: safe to log and show)."""

    accounts: tuple[str, ...] = ()
    threads: int = 0
    messages: int = 0
    chars: int = 0


def report(threads: Sequence[MailThread]) -> MailReport:
    return MailReport(tuple(sorted({thread.account for thread in threads})), len(threads),
                      sum(len(thread.messages) for thread in threads), sum(thread.chars for thread in threads))


# --------------------------------------------------------------------------
# Searches the planner asks for
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class SearchGrounding:
    """What a planner's search may name (context.ContextIndex.search_grounding builds it): the
    words of the owner's command, the addresses typed there, the people Jarvis supplied from the
    calendar or the briefing (address -> the words of their name and address) and the
    Message-IDs it supplied. Nothing that only email text supplied is here."""

    words: frozenset[str] = frozenset()
    addresses: frozenset[str] = frozenset()
    people: Mapping[str, frozenset[str]] = field(default_factory=dict, hash=False)
    msgids: frozenset[str] = frozenset()
    # Only the Ask planner sets these two (planner.AskPlanner._plan): ``synonyms`` lets a typed word of a
    # SYNONYM_GROUPS group ground the group's other words (in words and phrases, never in from: / to: / cc:);
    # ``time`` is the period the command's time words name, which Jarvis adds to the search (with_time_range).
    synonyms: bool = False
    time: "TimeRange | None" = None
    # Only the Ask planner sets this (planner.AskPlanner._plan, from date_search_allowed): ``time`` came from the
    # command's own words about the mail and starts at most MAX_DATE_ONLY_DAYS back, so a search with no word, name or
    # subject may run on those dates alone (the planner's search then passes ``date_only`` to check_query).
    date_only: bool = False

    def typed(self, word: str) -> bool:
        """``word`` (casefolded) is one the owner typed (or the same word with another ending)."""
        return any(same_word(word, typed) for typed in self.words)

    def word(self, word: str) -> bool:
        """``typed``, or (with ``synonyms``) a word of a SYNONYM_GROUPS group the command typed a word of."""
        if self.typed(word):
            return True
        return self.synonyms and any(_stem(word) in stems and any(_stem(typed) in stems for typed in self.words)
                                     for stems in _SYNONYM_STEMS)

    def named_people(self) -> dict[str, frozenset[str]]:
        """The supplied people the command names (a name or address word of theirs was typed)."""
        return {address: words for address, words in self.people.items()
                if any(len(word) >= 3 and word not in _ADDRESS_NOISE and self.typed(word) for word in words)}


def search_words(text: str) -> set[str]:
    """The words (letters and digits) of ``text``, casefolded."""
    return {word for word in re.findall(r"[^\W_]+", text.casefold()) if word}


def address_words(address: str) -> set[str]:
    """The words of an address or a domain, without the ones that say nothing about who it is."""
    return {word for word in search_words(address) if word not in _ADDRESS_NOISE}


def same_word(word: str, typed: str) -> bool:
    """``word`` and ``typed`` (casefolded) are the same word, or the same word with another
    ending ("budget" / "budgets", "confirmation" / "confirmed"): a shared start of four letters
    when one starts the other, else of six."""
    if word == typed:
        return True
    short, long_ = sorted((word, typed), key=len)
    if len(short) >= 4 and long_.startswith(short):
        return True
    common = 0
    for left, right in zip(word, typed):
        if left != right:
            break
        common += 1
    return common >= 6


def is_recent_query(query: Any) -> bool:
    """``query`` is RECENT_QUERY (its parts in any order, any case)."""
    if not isinstance(query, str):
        return False
    tokens = query.casefold().split()
    return len(tokens) == len(_RECENT_TOKENS) and set(tokens) == _RECENT_TOKENS


# The words that lead up to a newest-mail request's one stated period ("from", "I got", "in the"): they go with it.
_PERIOD_LEAD_RE = re.compile(r"(?: (?:that (?:came|arrived)(?: in)?|i (?:got|received)|from|in|over|during|within|received))?"
                             r"(?: (?:in|over|during|within|from|since))?(?: (?:the|this))?$")


def _without_period(text: str) -> str:
    """``text`` without its one period ("... from last week", "... today"); as it is when it has none, several or a
    day that does not exist. No shape test (mail_time_range): newest_request matches every other word of the command."""
    periods = _periods(text, datetime.now())[1]
    if len(periods) != 1 or periods[0][3].after is None:
        return text
    start, end = periods[0][0], periods[0][1]
    return (_PERIOD_LEAD_RE.sub("", text[:start].rstrip()) + text[end:]).strip(" ,:")


# Every first line of Jarvis's own newest-mail list says "inbox email" and its rows are numbered from "1) ".
def holds_newest_list(text: str) -> bool:
    """``text`` (a JARVIS turn of the conversation) is a newest-mail list: senders' names and subjects, so a run
    that is given it is treated like one given mail (no memory note)."""
    said = str(text or "")
    return "inbox email" in said and re.search(r"(?<!\S)1\) ", said) is not None


def newest_request(command: str, accounts: Collection[str] = ()) -> tuple[int, str] | None:
    """(how many, the account named or "") when the whole of ``command`` asks for the owner's newest emails by number
    ("list my 10 newest emails", "show my latest five emails", "what are my 3 most recent work emails from last week"),
    else None: a sender, a subject, "unread", "read me ..." or any other word makes it the planner's to read. It may
    state one period (time_range(command) is that period). ``accounts``: the aliases
    a request may name. The number is as asked (above NEWEST_MAX too); the words are the owner's own, never mail's."""
    text = " ".join(str(command or "").casefold().replace("\u2019", "'").split()).rstrip(".?! ")
    names = {str(alias).casefold(): str(alias) for alias in accounts if str(alias)}
    name = "|".join(re.escape(alias) for alias in sorted(names, key=len, reverse=True)) or r"(?!)"
    number = r"\d{1,4}|" + "|".join(sorted(_COUNT_WORDS, key=len, reverse=True))
    fresh = r"(?:newest|latest|most recent|last)"
    text = _without_period(text)
    found = re.fullmatch(
        r"(?:(?:hey |ok |okay )?jarvis,? )?(?:(?:can|could|would|will) you )?(?:please )?"
        r"(?:(?:list|show|give|what are|what're|what is|what's|whats)(?: out)?(?: me)?(?: out)? )?(?:(?:my|the) )?"
        rf"(?:(?P<before>{number}) {fresh}|{fresh} (?P<after>{number})) "
        rf"(?:(?P<box>{name}) )?(?:inbox )?(?:e-?mails?|mails?|messages?)"
        r"(?: i(?: have|'ve)? (?:got|received))?"
        rf"(?: (?:in|from|on) (?:my |the )?(?:(?P<inbox>{name}) )?(?:inbox|e-?mail|mail|gmail)(?: account)?"
        rf"| (?:in|from|on) (?:my |the )?(?P<account>{name}) account"
        rf"| (?:in|from|on) (?:my |the )?(?P<bare>{name})"
        r"| (?:across|on|in|from) (?:both|all)(?: of)?(?: my| the)? (?:accounts|inboxes))?"
        r"(?:,? (?:please|sir|jarvis))*", text)
    if found is None:
        return None
    said = found.group("before") or found.group("after")
    count = int(said) if said.isdigit() else _COUNT_WORDS[said]
    if count < 1:
        return None
    alias = found.group("box") or found.group("inbox") or found.group("account") or found.group("bare") or ""
    return count, names.get(alias, "")


def check_query(query: Any, grounding: SearchGrounding | None = None, *, recent: bool = False,
                extra_chars: int = 0, extra_tokens: int = 0, date_only: bool = False) -> str:
    """``query`` with its spaces tidied, when Jarvis may run it; else QueryRefused. With ``recent``
    (an Ask's own search only) RECENT_QUERY is allowed too, when the command is about mail. ``extra_chars`` and
    ``extra_tokens`` are what Jarvis itself added in code (with_time_range_counted: the command's dates and the
    brackets round the planner's search): they do not count against MAX_QUERY_CHARS / MAX_QUERY_TOKENS.
    ``date_only`` (an Ask's own search only; the planner passes it when Jarvis put the dates of a period the command
    ties to the mail on this very search, and that period is recent: date_search_allowed) lets a search with no word,
    name or subject run on its after: date, but only in the inbox or sent mail: no folder given means "in:inbox" is
    added, any other folder (starred, important, snoozed) or a left-out folder is still refused as too broad, and so is an
    OR, a bracket group or an empty operator (they could reach past the folder). Dates the
    planner wrote never count: they were replaced before this check. Everything else refused stays refused."""
    if not isinstance(query, str):
        raise QueryRefused("The search is not text")
    text = " ".join(query.split())
    if not text:
        raise QueryRefused("The search is empty")
    if recent and is_recent_query(text):
        if grounding is not None and not grounding.words & _MAIL_COMMAND_WORDS:
            raise QueryRefused("Jarvis reads your latest mail only when you ask about your email")
        return RECENT_QUERY
    if len(text) - max(0, extra_chars) > MAX_QUERY_CHARS:
        raise QueryRefused(f"The search is too long ({len(text) - max(0, extra_chars)} characters, "
                           f"at most {MAX_QUERY_CHARS})")
    if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in query) or has_format(query) \
            or any(char in "<>|\\`;[]*=" for char in text):
        raise QueryRefused("The search has characters Jarvis does not allow")
    if _URL_RE.search(text):
        raise QueryRefused("The search names a web address")
    if _SENSITIVE_RE.search(text):
        raise QueryRefused("Jarvis does not search mail for passwords, codes, sign-ins, security, banking or "
                           "account recovery")
    if text.count('"') % 2:
        raise QueryRefused("The search's quotes do not match")
    tokens = _TOKEN_RE.findall(text)
    if len(tokens) - max(0, extra_tokens) > MAX_QUERY_TOKENS:
        raise QueryRefused("The search has too many parts")
    named = grounding.named_people() if grounding is not None else {}
    narrowing = False
    folders: list[tuple[str, bool]] = []   # every in: value and whether it is negated (a date-only search's folder)
    dated = False                          # the search carries an after: date
    depth = 0
    # A from: / to: / cc: names a person: what follows it (its value, or the quoted phrase or bracket group after an
    # empty "from:") is checked as a person's name or address (_owned_who: typed words only), never with the fixed
    # related words, which only ground what the mail is about.
    waiting: bool | None = None            # an empty from: / to: / cc: is waiting for its value (True: negated)
    who_groups: list[tuple[int, bool]] = []   # the bracket depths of such groups (and whether negated)
    for token in tokens:
        who: bool | None = who_groups[-1][1] if who_groups else None
        if waiting is not None and token not in ("OR", "AND", "-"):
            pending, waiting = waiting, None
            if token in ("(", "{"):
                depth += 1
                who_groups.append((depth, pending))
                continue
            if token not in (")", "}"):
                who = pending
        if token in ("(", "{"):
            depth += 1
            continue
        if token in (")", "}"):
            depth -= 1
            if depth < 0:
                raise QueryRefused("The search's brackets do not match")
            while who_groups and who_groups[-1][0] > depth:
                who_groups.pop()
            continue
        if token.startswith('"'):
            if len(token) < 3 or not _plain(token[1:-1]):
                raise QueryRefused("A quoted phrase in the search is empty or has odd characters")
            if who is not None:
                narrowing = _owned_who(token[1:-1].strip(), grounding, named, who) or narrowing
            else:
                narrowing = _owned_text(token[1:-1], grounding, named) or narrowing
            continue
        if token in ("OR", "AND", "-"):
            continue
        negated = token.startswith("-")
        word = token[1:] if negated else token
        name, colon, value = word.partition(":")
        if colon and name.casefold() in _OPERATORS:
            operator = name.casefold()
            if not value:   # "subject:" before a quoted phrase or a bracket group, checked on its own
                if _OPERATORS[operator] not in ("who", "text"):
                    raise QueryRefused(f"{operator}: needs a value")
                if _OPERATORS[operator] == "who":
                    waiting = negated
                continue
            _check_value(operator, value)
            kind = _OPERATORS[operator]
            if operator == "in":
                folders.append((value.lower(), negated))     # lower: a long s never folds into "sent"
            elif operator == "after" and not negated:
                dated = True
            if kind == "who":
                narrowing = _owned_who(value, grounding, named, negated) or narrowing
            elif kind == "text" and not negated:
                narrowing = _owned_text(value, grounding, named) or narrowing
            elif kind == "msgid":
                if grounding is not None and value.strip("<>").casefold() not in grounding.msgids:
                    raise QueryRefused("The search names an email Jarvis didn't show the planner")
                narrowing = narrowing or not negated
            continue
        if colon and name:
            raise QueryRefused(f"Jarvis does not run searches with {_short(name)}:")
        if not _plain(word):
            raise QueryRefused("A word in the search has odd characters")
        if who is not None:
            narrowing = _owned_who(word, grounding, named, negated or who) or narrowing
            continue
        if negated:
            continue   # leaving mail out never reads more of it
        narrowing = _owned_text(word, grounding, named) or narrowing
    if depth != 0:
        raise QueryRefused("The search's brackets do not match")
    if not narrowing:
        # Flat parts only (Gmail ANDs them): an OR, a bracket group, a lone "-" or an empty operator could reach past the
        # inbox and sent mail ("in:inbox OR is:starred", "-(in:inbox)", "from:(in:inbox)").
        flat = not any(token == "-" or token.upper() == "OR" or token in ("(", ")", "{", "}") or token.endswith(":")
                       for token in tokens)
        if not (date_only and dated and flat
                and all(folder in ("inbox", "sent") and not negated for folder, negated in folders)):
            raise QueryRefused("The search is too broad (it needs a word, a name or a subject of 3 or more letters)")
        if not folders:
            text = f"in:inbox {text}"      # a dates-only search never reads more than the inbox
    return text


def _owned_text(text: str, grounding: SearchGrounding | None, named: Mapping[str, frozenset[str]]) -> bool:
    """A word, phrase or subject: each word of 3+ letters must be the owner's (typed, or a word of a
    person the command names); True when one of them narrows the search."""
    narrows = False
    for word in search_words(text):
        if len(word) < 3 or word in _FREE_WORDS:
            continue
        if grounding is not None and not grounding.word(word) \
                and not any(word in words for words in named.values()):
            raise QueryRefused("The search uses words you didn't type; Jarvis searches only for what you asked")
        narrows = True
    return narrows


def _in_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def is_security_sender(address: str, *, own_domains: Collection[str] = ()) -> bool:
    """``address`` (or a bare domain) belongs to an account-security or payment sender: its domain
    is one of _SECURITY_DOMAINS or a subdomain of one, unless it is one of ``own_domains`` (the
    owner's own work domain: only the follow-up list passes them), or its local part is one of
    _SECURITY_LOCALS (never exempt). A search Jarvis builds (the Ask's, a meeting prep's) asks with
    no ``own_domains``."""
    folded = str(address or "").strip().casefold().strip("<>")
    local, at, domain = folded.rpartition("@")
    host = domain if at else folded
    owned = {str(item).strip().casefold().strip(".") for item in own_domains if str(item).strip()}
    if any(_in_domain(host, blocked) for blocked in _SECURITY_DOMAINS) \
            and not any(_in_domain(host, mine) for mine in owned):
        return True
    return bool(at) and local in _SECURITY_LOCALS


def sensitive_thread(thread: MailThread) -> bool:
    """A thread the latest-mail search (RECENT_QUERY, which names nothing) never hands over: a message
    from an account-security or payment sender, or a subject about passwords, codes, sign-ins,
    security, banking or account recovery (what an injected instruction would fish for)."""
    subjects = [thread.subject] + [message.subject for message in thread.messages]
    if any(_SENSITIVE_RE.search(subject or "") for subject in subjects):
        return True
    return any(person.email and is_security_sender(person.email)
               for message in thread.messages for person in (message.sender, *message.reply_to) if person)


def _owned_who(value: str, grounding: SearchGrounding | None, named: Mapping[str, frozenset[str]],
               negated: bool) -> bool:
    """A from: / to: / cc: value: never an account-security sender; with ``grounding``, an address
    typed in the command, a person the command names, or words the command has."""
    folded = value.casefold().strip("<>")
    if folded == "me":
        return False
    at = "@" in folded
    if is_security_sender(folded):
        raise QueryRefused("Jarvis does not search mail from account-security or payment senders")
    words = {word for word in address_words(folded) if len(word) >= 3}
    if not words:
        raise QueryRefused("The search is too broad (it needs a name or an address of 3 or more letters)")
    if negated or grounding is None:
        return not negated
    if at and (folded in grounding.addresses or folded in named):
        return True
    if all(grounding.typed(word) or any(word in person for person in named.values()) for word in words):
        return True
    raise QueryRefused("The search names someone you didn't mention; Jarvis searches only for what you asked")


def _short(text: str) -> str:
    return text if len(text) <= 20 and text.replace("_", "").isalnum() else "that operator"


def _plain(text: str) -> bool:
    """Letters, digits, spaces and a little punctuation (names with accents included)."""
    return (any(char.isalnum() for char in text)
            and all(char.isalnum() or char.isspace() or char in _PUNCTUATION for char in text))


def _check_value(operator: str, value: str) -> None:
    kind = _OPERATORS[operator]
    value_folded = value.casefold()
    ok = {
        "who": lambda: bool(_WHO_RE.fullmatch(value)),
        "text": lambda: _plain(value),
        "date": lambda: bool(_DATE_RE.fullmatch(value)),
        "age": lambda: bool(_AGE_RE.fullmatch(value_folded)),
        "in": lambda: value_folded in _IN_VALUES,
        "is": lambda: value_folded in _IS_VALUES,
        "has": lambda: value_folded in _HAS_VALUES,
        "category": lambda: value_folded in _CATEGORIES,
        "msgid": lambda: bool(_MSGID_RE.fullmatch(value)),
    }[kind]()
    if not ok:
        if operator == "in":
            raise QueryRefused("Jarvis searches only the inbox, sent, starred, important or snoozed mail (never "
                               "spam or trash)")
        raise QueryRefused(f"{operator}: has a value Jarvis does not allow")


# --------------------------------------------------------------------------
# What Jarvis computes in code: time words -> Gmail dates, and a short fixed list of related words
# --------------------------------------------------------------------------

# A typed word of a group lets a search use the group's other words too ("internships or jobs" may search
# internship, job, application, interview, recruiter, offer, position, role). Nothing else widens a search, and
# the planner never extends this list: it is fixed here. "apply by" is two words; "by" is too short to matter.
SYNONYM_GROUPS: dict[str, frozenset[str]] = {
    "career": frozenset({"internship", "internships", "job", "jobs", "application", "applications", "interview",
                         "recruiter", "offer", "position", "role"}),
    "deadline": frozenset({"deadline", "deadlines", "due", "apply", "submit", "closes"}),
}


def _stem(word: str) -> str:
    return word[:-1] if word.endswith("s") and len(word) > 3 else word


_SYNONYM_STEMS = tuple(frozenset(_stem(word) for word in group) for group in SYNONYM_GROUPS.values())


@dataclass(frozen=True)
class TimeRange:
    """The period a command's time words name: mail on or after ``after`` (a local date) and before ``before``."""

    after: date | None = None
    before: date | None = None

    def operators(self) -> str:
        """Gmail's words for it: "after:2026/12/06 before:2026/12/07" (dates are checked by check_query)."""
        parts = [f"after:{self.after:%Y/%m/%d}"] if self.after else []
        parts += [f"before:{self.before:%Y/%m/%d}"] if self.before else []
        return " ".join(parts)


_NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                 "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "couple": 2, "few": 3}
# The numbers a newest-mail request may spell out (newest_request).
_COUNT_WORDS = {**{word: count for word, count in _NUMBER_WORDS.items() if word not in ("a", "an", "couple", "few")},
                "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
                "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "hundred": 100}
_SPAN_RE = re.compile(r"\b(?:last|past|previous)\s+(?:(\d{1,3}|an?|one|two|three|four|five|six|seven|eight|nine|ten|"
                      r"eleven|twelve|(?:a\s+)?couple(?:\s+of)?|(?:a\s+)?few)\s+)?(hour|day|week|month)s?\b")
_THIS_RE = re.compile(r"\bthis\s+(week|month)\b")
_TODAY_RE = re.compile(r"\btoday\b")
_YESTERDAY_RE = re.compile(r"\byesterday\b")
_WEEKDAYS = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2, "thursday": 3,
             "thu": 3, "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6}
_MONTHS = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4, "may": 5,
           "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
           "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12}
_SINCE_WEEKDAY_RE = re.compile(r"\bsince\s+(?:last\s+)?(" + "|".join(sorted(_WEEKDAYS, key=len, reverse=True)) + r")\b")
_SINCE_DAY_RE = re.compile(r"\bsince\s+(today|yesterday)\b")     # up to now: no end, unlike "yesterday" alone
_SINCE_RE = re.compile(r"\bsince\s+(?:the\s+)?$")
_MONTH_PATTERN = "|".join(sorted(_MONTHS, key=len, reverse=True))
_SINCE_MONTH_DAY_RE = re.compile(rf"\bsince\s+({_MONTH_PATTERN})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b")
_SINCE_DAY_MONTH_RE = re.compile(rf"\bsince\s+(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_PATTERN})\b")
# A date operator of the planner's, alone (a "-" in front of it, no bracket or quote in its value): one token of _TOKEN_RE.
_OWN_DATE_TOKEN_RE = re.compile(r'-?(?:after|before|newer_than|older_than):[^\s(){}"]*', re.IGNORECASE)


def _months_back(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    last = [31, 29 if year % 4 == 0 and (year % 100 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30,
            31][month - 1]
    return date(year, month, min(day.day, last))


def _calendar_day(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _periods(command: str, now: datetime) -> tuple[str, list[tuple[int, int, str, TimeRange]]]:
    """(the command casefolded with its spaces tidied, every period it names as (start, end, kind, the period)): kind
    is "day" (today, yesterday), "this" (this week / month), "span" (last / past N units) or "since"."""
    folded = " ".join(str(command or "").casefold().split())
    today = now.date()
    found: list[tuple[int, int, str, TimeRange]] = []
    for match in _SINCE_DAY_RE.finditer(folded):
        back = 1 if match.group(1) == "yesterday" else 0
        found.append((match.start(), match.end(), "since", TimeRange(today - timedelta(days=back))))
    for match in _TODAY_RE.finditer(folded):
        if not _SINCE_RE.search(folded[:match.start()]):
            found.append((match.start(), match.end(), "day", TimeRange(today)))
    for match in _YESTERDAY_RE.finditer(folded):
        if not _SINCE_RE.search(folded[:match.start()]):
            found.append((match.start(), match.end(), "day", TimeRange(today - timedelta(days=1), today)))
    for match in _THIS_RE.finditer(folded):
        found.append((match.start(), match.end(), "this",
                      TimeRange(today - timedelta(days=today.weekday()) if match.group(1) == "week"
                                else today.replace(day=1))))
    for match in _SPAN_RE.finditer(folded):
        word, unit = re.sub(r"^a\s+", "", match.group(1) or "a").split()[0], match.group(2)
        count = int(word) if word.isdigit() else _NUMBER_WORDS.get(word, 1)
        if count < 1:
            continue
        if unit == "hour":
            after = (now - timedelta(hours=min(count, 24 * 366))).date()
        elif unit == "day":
            after = today - timedelta(days=min(count, 3650))
        elif unit == "week":
            after = today - timedelta(weeks=min(count, 520))
        else:
            after = _months_back(today, min(count, 120))
        found.append((match.start(), match.end(), "span", TimeRange(after)))
    for match in _SINCE_WEEKDAY_RE.finditer(folded):
        back = (today.weekday() - _WEEKDAYS[match.group(1)]) % 7 or 7
        found.append((match.start(), match.end(), "since", TimeRange(today - timedelta(days=back))))
    for match in _SINCE_MONTH_DAY_RE.finditer(folded):
        found.append((match.start(), match.end(), "since", _since(today, _MONTHS[match.group(1)], int(match.group(2)))))
    for match in _SINCE_DAY_MONTH_RE.finditer(folded):
        found.append((match.start(), match.end(), "since", _since(today, _MONTHS[match.group(2)], int(match.group(1)))))
    return folded, found


def _widest(found: Sequence[TimeRange]) -> TimeRange | None:
    found = [item for item in found if item.after is not None]
    if not found:
        return None
    after = min(item.after for item in found if item.after)
    before = max(item.before for item in found if item.before) if all(item.before for item in found) else None
    return TimeRange(after, before)


def time_range(command: str, now: datetime) -> TimeRange | None:
    """The period ``command`` names, from the owner's local ``now``: today (after today), yesterday (after
    yesterday, before today), this week (since Monday) / this month (since the 1st), last / past N hours / days /
    weeks / months or "past week" / "last month" (rolling: after the date that long ago), since <weekday> (the
    latest one before today) or since <month day> (this year, else last year). Several: the widest. None when it
    names none. The words are the owner's own; email text is never looked at. Wherever they appear: what Jarvis
    adds to a search is mail_time_range (the newest-mail list, whose other words newest_request matched, takes this)."""
    return _widest([item[3] for item in _periods(command, now)[1]])


# A stated period is put on a search only in a few unambiguous shapes (mail_time_range). Anything else is left to the
# planner, as it wrote its search: a wrong range forced is worse than one missed.
_MAIL_NOUN = r"(?:e-?mails?|mails?|messages?|inbox|threads?)"
_PUNCTUATION_RE = re.compile(r"[.,;:?!]")

# Never (1): the command asks Jarvis to write, send or answer something: such a verb opens one of its clauses. "who do I
# need to reply to" asks a question; "Reply to Ana." is an instruction.
_CLAUSES_RE = re.compile(r"[.,;:?!\u2014]|\s[-\u2013]\s|\b(?:and|then|but|so)\b")
_WRITE_RE = re.compile(
    r"\s*(?:(?:hey|ok|okay|also|now|please|jarvis|go ahead|can you|could you|would you|will you|i want you to|"
    r"i need you to|i want to|i'd like to|let's|just|quickly|quick|real quick|kindly|actually|maybe|simply|then|"
    r"first)\s+)*"
    r"(?:reply|respond|answer|draft|compose|write|forward|(?:tell|ask|remind) (?!me\b|us\b)\w+|"
    # "send me my emails from last week", "send me a list of everyone who emailed me" ask to be shown them
    r"send (?!(?:me|us) (?:(?!(?:to|draft|reply)\b)[\w'-]+ ){0,6}?"
    r"(?:e-?mails?|mails?|messages?|inbox|threads?|emailed|mailed|messaged|wrote)\b)|"
    r"let (?!me\b|us\b)[\w' ]+? know|(?:e-?mail|message|text) (?!(?:me|us|from|about|of|that|which|i|address(?:es)?|"
    r"messages?|threads?|alerts?|updates?|summary|summaries|list|search)\b)\w+)\b")
# Never (2): the period's own clause is about what he did or what happened to him ("I sent my application yesterday",
# "I've been sick since Monday"). "emails I got / sent / received" is about the mail itself, not about him.
_MAIL_I_RE = re.compile(
    rf"\b(?:{_MAIL_NOUN}|ones?)\s+(?:that\s+)?(?:(?:did|have) i|i(?:'ve| have)?)\s+(?:got(?:ten)?|get|received?|sent|had)\b|"
    rf"\bi(?:'ve| have)? (?:got|received) (?:(?:an?|any|some|the|\w+) )?(?:e-?mails?|mails?|messages?)\b|"
    rf"\b(?:did|do|have) i (?:get|got|gotten|have|had|receive|received) (?:(?:an?|any|some|the|new) ){{0,2}}"
    rf"(?:[\w-]+ )?{_MAIL_NOUN}\b")
_I_RE = re.compile(r"\bi\b")
# Never (3): after a word that leaves the period out.
_LEFT_OUT_RE = re.compile(r"\b(?:except|excluding|other than|apart from|besides|not|before|until|till|older than|"
                          r"without|skip(?:ping)?|ignor(?:e|ing))\b")

# A request to find mail: it starts by asking or with the mail, speaks of mail, and does not ask what is due.
_ASKS_RE = re.compile(
    r"\s*(?:(?:hey|ok|okay|so|and|please|jarvis|can you|could you)\b[,\s]*)*(?:(?:who|what|which|any|anyone|anybody|"
    r"anything|did|do|does|have|has|is|are|show|list|give|find|get|pull|search|check|summari[sz]e|tell me|go through|"
    r"look|read|send me)\b|(?:(?:my|the|any|all) )?(?:[\w-]+ )?(?:e-?mails?|mails?|messages?|inbox)\b)")
_MENTIONS_MAIL_RE = re.compile(rf"\b(?:{_MAIL_NOUN}|gmail|emailed|mailed|messaged|wrote|sent me|came in)\b")
_WHATS_DUE_RE = re.compile(r"\bwhat(?:'s| is| are)? due\b|\b(?:is|are) due\b")
# Shape 1: the period opens the command, then a comma, colon or dash, then that request.
_OPENING_RE = re.compile(r"(?:(?:hey|ok|okay|so|and|please|jarvis)\b[,\s]*)*"
                         r"(?:(?:in|over|for|from|during|within|since)\s+)?(?:the\s+)?")
_SEPARATOR_RE = re.compile(r"\s*(?:[,:]|\.(?=\s)|[-\u2013\u2014](?=\s))")   # a dictated full stop too
# ... or, as dictated, runs straight into it: "yesterday who emailed me ...", "last week can you give me ...".
_ASKS_NEXT_RE = re.compile(
    r"\s+(?=(?:hey|ok|okay|so|and|please|jarvis|can you|could you|who|what|which|any|anyone|anybody|anything|did|show|"
    r"list|give|find|get|pull|search|check|summari[sz]e|tell me|go through|look|read|send me|(?:is|are) there|"
    r"(?:has|have) (?:anyone|anybody|i)|(?:do|does) (?:i|anyone))\b)")
# Shape 3: "who emailed me ... <period>", the period ending the clause.
_WHO = r"who(?:'s| has| have)?"
# ... or asked yes / no: "did Ana email me ...", "has anyone emailed me ...", "did anyone reply to me ..." (a subject of
# one to three words, never "I"). "did" takes the plain verb and "has / have" the past one, so "have Ana email me the
# slides today" (an instruction) is no question.
_ME_PAST = (r"(?:(?:e-?mailed|mailed|messaged|sent)\s+me|"
            r"(?:wrote|written|replied|responded|got(?:ten)?\s+back)(?:\s+to)?\s+me)")
_ME_PLAIN = r"(?:(?:e-?mail|mail|message|send)\s+me|(?:write|reply|respond|get\s+back)(?:\s+to)?\s+me)"
# A subject's words are never "I", a linking word, a verb of saying or meaning, or a contraction ("did Ana promise to get
# back to me this week?", "did Ana say she'd email me today?": the period belongs to the promise).
_NOT_SUBJECT = (r"(?:i|to|that|if|whether|ever|already|say|says|said|tell|told|promise[sd]?|ask(?:ed)?|want(?:ed)?|"
                r"plan(?:ned)?|agree[sd]?|try|tried|forg[eo]t|offer(?:ed)?|mean|meant|need(?:ed)?|expect(?:ed)?|"
                r"[\w.-]+'(?:d|ll|re|ve))\b")
_SUBJECT_WORD = rf"(?!{_NOT_SUBJECT})[\w'.-]+"
_SUBJECT = rf"(?:{_SUBJECT_WORD}\s+){{0,2}}{_SUBJECT_WORD}"
_WHO_ME_RE = re.compile(rf"\b(?:{_WHO}\s+(?:{_ME_PAST}|(?:e-?mails?|mails?|messages?)\s+me)|did\s+{_SUBJECT}\s+{_ME_PLAIN}|"
                        rf"(?:has|have)\s+{_SUBJECT}\s+{_ME_PAST})\b")
_WHO_LINK_RE = re.compile(r"\b(?:(?:in|over|during|within)\s+(?:the\s+)?|(?:for|from)\s+the\s+)$")
_BARE_PERIODS = frozenset({"today", "yesterday", "this week", "last week"})
_CLAUSE_END_RE = re.compile(r"\s*(?:(?:please|sir|jarvis)\b\s*)*(?:[,;.?!]|$)")
# Shape 2: the period attached to the mail by a linking word ("since ..." needs none: the word is in the period).
_LINK = (r"(?:(?:from|in|over|during|within|received|that came in|came in|i got|i received|i sent|i've got|i've had|"
         r"i've received|i have had|did i get|have i had)\s+)")
_DETERMINER = r"(?:(?:the|this)\s+)?"
_ATTACHED_RE = re.compile(rf"\b(?:(?:{_MAIL_NOUN}|what|anything)\s+{_LINK}+|{_WHO} (?:emailed|messaged|wrote(?: to)?) me"
                          rf"\s+{_LINK}*){_DETERMINER}$")
_ATTACHED_SINCE_RE = re.compile(rf"\b(?:(?:{_MAIL_NOUN}|anything)\s+{_LINK}*|{_WHO} (?:emailed|messaged|wrote(?: to)?) me"
                                rf"\s+(?:about (?:[\w'-]+\s+){{1,4}})?)$")
_OF_MAIL_RE = re.compile(rf"\s+of\s+(?:(?:my|the)\s+)?{_MAIL_NOUN}\b")          # "the last 2 weeks of emails"
_OF_RE = re.compile(r"\s+of\b")                                                   # "the last week of term"
_OWNS_MAIL_RE = re.compile(r"(?:'s|s'|')\s+(?:[\w-]+\s+)?(?:e-?mails?|mails?|messages?)\b")   # "today's job emails"
# The command is nothing but the period ("during the last month").
_BARE_RE = re.compile(r"(?:(?:from|in|over|during|within)\s+)?(?:the\s+)?")
_COMMAND_END_RE = re.compile(r"(?:,?\s*(?:please|sir|jarvis)\b)*[\s.?!]*$")
# Shape 4: a closing clause after a comma, behind a request to find mail: "find job emails, last 2 weeks".
_CLOSING_RE = re.compile(r",\s*(?:(?:in|over|from|during|within)\s+)?(?:the\s+)?$")
# Shape 5: the clause starts with the mail and the period is the command's last words: "job emails ... this week" ...
_STARTS_WITH_MAIL_RE = re.compile(
    r"\s*(?:(?:hey|ok|okay|so|and|please|jarvis|can you|could you)\s+)*"
    r"(?:(?:show|find|list|give|get|send(?=\s+me\b)|pull up|search|check|go through|read|summari[sz]e)\s+(?:me\s+)?)?"
    r"(?:(?:any|all|my|the|some|new|recent|are there|is there|(?:do|did|have) i (?:get|got|gotten|have|had|receive|"
    r"received))\s+(?:an?\s+)?)*(?:(?!about\b)[\w-]+\s+)?"
    r"(?:e-?mails?|mails?|messages?|inbox|threads?)\b")
# ... and goes on about a topic, not with a statement ("emails saying the office was closed yesterday").
_STATEMENT_RE = re.compile(r"\b(?:is|are|was|were|be|been|will|that|what|when|if|whether|said|says|saying|mentions?|"
                           r"mentioning|"
                           r"happen(?:s|ed|ing)?|ends?|ended|starts?|started|closes?|closed|opens?|opened|moved|"
                           r"cancell?ed)\b")
# ... unless the period belongs to what the mail says: a thing that happens or is due right before it or anywhere in
# what the mail is about ("about / with / for / regarding ..."), "about / for / by / on <period>", "asking me to confirm
# <period>".
_LINK_TAIL_RE = re.compile(r"(?:\s+(?:from|in|over|during|within|the|this))*\s*$")
_HAPPENING = (
    r"(?:class(?:es)?|meetings?|events?|interviews?|exams?|midterms?|finals?|tests?|quiz(?:zes)?|deadlines?|"
    r"assignments?|homework|office hours|practices?|ceremon(?:y|ies)|sales?|zoom links?|boarding pass(?:es)?|flights?|"
    r"trips?|invoices?|rent|bills?|payments?|fees?|tuition|orders?|appointments?|calls?|lectures?|sessions?|shifts?|"
    r"fairs?|part(?:y|ies)|dinners?|lunch(?:es)?|games?|concerts?|conferences?|workshops?|webinars?|seminars?|"
    r"orientations?|presentations?|demos?|hackathons?|reservations?|bookings?|deliver(?:y|ies)|due|closing|ending|"
    r"starting|opening|expiring|coming up|later)")
_HAPPENING_RE = re.compile(rf"\b{_HAPPENING}\b")
_OBJECT_RE = re.compile(rf"\b(?:about|with|for|regarding)\b.*\b{_HAPPENING}\b")
_CONTENT_END_RE = re.compile(
    rf"\b(?:{_HAPPENING}|about|for|by|on|to\s+[\w'-]+(?:\s+(?:something|anything|it|that|this|them))?)$")


def _finds_mail(text: str) -> bool:
    return bool(_ASKS_RE.match(text) and _MENTIONS_MAIL_RE.search(text) and not _WHATS_DUE_RE.search(text))


def _about_something_else(words: str) -> bool:
    """``words`` (what stands before a closing period) name or end in something the period belongs to."""
    return bool(_CONTENT_END_RE.search(_LINK_TAIL_RE.sub("", words)) or _OBJECT_RE.search(words))


def _states_the_mails_date(folded: str, start: int, end: int, kind: str) -> bool:
    """The period at ``folded[start:end]`` is in one of the shapes that say when the mail came; False when unsure.
    (A command that asks to write something is turned away whole by mail_time_range.)"""
    before, after = folded[:start], folded[end:]
    clause_before = _PUNCTUATION_RE.split(before)[-1]
    clause = clause_before + folded[start:end] + _PUNCTUATION_RE.split(after)[0]
    if _LEFT_OUT_RE.search(before) or _I_RE.search(_MAIL_I_RE.sub(" ", clause)):
        return False
    if kind in ("span", "this"):
        if _OF_MAIL_RE.match(after):
            return True
        if _OF_RE.match(after):
            return False
    owned = _OWNS_MAIL_RE.match(after)
    if owned:                             # "today's job emails", not "today's interview email"
        return not _HAPPENING_RE.search(owned.group(0))
    if after.startswith(("'", "s'")):     # "last week's meeting"
        return False
    opened = _SEPARATOR_RE.match(after) or _ASKS_NEXT_RE.match(after)
    if _OPENING_RE.fullmatch(before) and opened and _finds_mail(after[opened.end():]):
        return True
    since = kind == "since" or before.endswith("since ")
    who = _WHO_ME_RE.search(clause_before)
    if who and _CLAUSE_END_RE.match(after):
        if since or (kind == "span" and _WHO_LINK_RE.search(clause_before)):
            return True
        about = clause_before[who.end():]   # what the mail is about: a bare period may belong to it
        if folded[start:end] in _BARE_PERIODS and not (_STATEMENT_RE.search(about) or _about_something_else(about)):
            return True
    if (_ATTACHED_SINCE_RE if since else _ATTACHED_RE).search(before[:-len("since ")] if before.endswith("since ")
                                                              else before):
        return True
    if not _COMMAND_END_RE.match(after):
        return False
    if _BARE_RE.fullmatch(before):
        return True
    closing = _CLOSING_RE.search(before)
    if closing:
        head = before[:closing.start()]
        return _finds_mail(head) and not _about_something_else(head)
    return bool(_STARTS_WITH_MAIL_RE.match(clause_before) and not _STATEMENT_RE.search(clause_before)
                and not _about_something_else(clause_before))


def mail_time_range(command: str, now: datetime) -> TimeRange | None:
    """The period of ``time_range`` that ``command`` states for the mail in a shape that leaves no doubt: the one Jarvis
    puts on a search of the Ask. The shapes: "last 2 weeks, who emailed me ..." (dictated, the
    comma may be missing), "who emailed me ... yesterday / in the last month / since <day>", "emails from / I got / that
    came in <period>", "the last 2 weeks of emails", "today's emails",
    "find job emails, last 2 weeks", "job emails ... this week". Never when the command asks to write or answer, in a
    clause about what he did, or after "except / not / before". None otherwise ("my interview today", "the invoice for
    last month"): the planner's search then stays as it wrote it."""
    folded, found = _periods(str(command or "").replace("\u2019", "'"), now)
    # what runs straight on after a period, as dictated, opens a clause too: "today can you email Ana ..."
    clauses = _CLAUSES_RE.split(folded) + [folded[item[1]:].lstrip(" ,.:-") for item in found]
    if any(_WRITE_RE.match(clause) for clause in clauses):
        return None
    return _widest([item[3] for item in found if _states_the_mails_date(folded, item[0], item[1], item[2])])


def date_search_allowed(span: TimeRange | None, today: date) -> bool:
    """A search with no word, name or subject may run on ``span`` alone ("summarise my inbox from today", "my sent
    emails from the last 3 weeks"): ``span`` is what mail_time_range made from the owner's command (so tied to the
    mail, never a date the planner wrote) and it starts at most MAX_DATE_ONLY_DAYS before ``today`` (and not after it)."""
    if span is None or span.after is None:
        return False
    return 0 <= (today - span.after).days <= MAX_DATE_ONLY_DAYS


def _since(today: date, month: int, day: int) -> TimeRange:
    when = _calendar_day(today.year, month, day)
    if when is not None and when > today:
        when = _calendar_day(today.year - 1, month, day)
    return TimeRange(when)


def _enclosed(text: str) -> bool:
    """``text`` is one bracketed group: its first "(" closes at its last character."""
    if not (text.startswith("(") and text.endswith(")")):
        return False
    depth = 0
    for position, char in enumerate(text):
        depth += (char == "(") - (char == ")")
        if depth == 0:
            return position == len(text) - 1
    return False


def _rebuild(query: str) -> str | None:
    """``query`` without the planner's own date operators (anywhere, after a "(" or a "-" too; a bracket group or an OR
    left empty by that goes with them), the rest exactly as written. None when a quote does not match (check_query
    refuses that query on its own)."""
    if query.count('"') % 2:
        return None
    out: list[tuple[str, bool]] = []     # (token, a space came before it)
    last_end = 0
    for match in _TOKEN_RE.finditer(query):
        token = match.group(0)
        spaced = bool(query[last_end:match.start()].strip() == "" and last_end != match.start())
        last_end = match.end()
        if _OWN_DATE_TOKEN_RE.fullmatch(token):
            if out and out[-1][0] == "-":
                out.pop()
            continue
        if token in ("OR", "AND") and (not out or out[-1][0] in ("(", "{", "OR", "AND", "-")):
            continue
        if token in (")", "}"):
            while out and out[-1][0] in ("OR", "AND", "-"):
                out.pop()
            if out and out[-1][0] in ("(", "{"):
                out.pop()
                while out and (out[-1][0].endswith(":") or out[-1][0] == "-"):
                    out.pop()
                continue
        out.append((token, spaced))
    while out and out[-1][0] in ("OR", "AND", "-"):
        out.pop()
    text = ""
    for index, (token, spaced) in enumerate(out):
        if index and spaced and out[index - 1][0] not in ("(", "{") and token not in (")", "}"):
            text += " "
        text += token
    return text


def only_dates(query: str) -> bool:
    """``query`` holds date operators and nothing else: taking them out leaves no search."""
    return bool(query.strip()) and _rebuild(query) == ""


def with_time_range_counted(query: str, span: TimeRange | None) -> tuple[str, int, int]:
    """(``with_time_range``, the characters and the tokens Jarvis added to what the planner wrote: the dates and the
    brackets). check_query does not count them against MAX_QUERY_CHARS / MAX_QUERY_TOKENS."""
    if span is None or not span.operators():
        return query, 0, 0
    base = _rebuild(query)
    if not base or not base.strip():
        return query, 0, 0
    text = base
    if re.search(r"(?<!\S)OR(?!\S)", text) and not _enclosed(text):
        text = f"({text})"
    final = f"{text} {span.operators()}"
    base = " ".join(base.split())
    final = " ".join(final.split())
    return final, len(final) - len(base), len(_TOKEN_RE.findall(final)) - len(_TOKEN_RE.findall(base))


def with_time_range(query: str, span: TimeRange | None) -> str:
    """``query`` carrying ``span``: the planner's own after: / before: / newer_than: / older_than: (outside quotes,
    after a bracket or a "-" too) are replaced by Jarvis's, so the search covers exactly what the command said; a query
    with OR is bracketed first so the dates apply to all of it. ``query`` unchanged without a period."""
    return with_time_range_counted(query, span)[0]


# --------------------------------------------------------------------------
# Threads
# --------------------------------------------------------------------------

def _header(headers: Any, name: str) -> str:
    for entry in headers if isinstance(headers, list) else ():
        if isinstance(entry, dict) and str(entry.get("name", "")).casefold() == name:
            value = entry.get("value")
            return value if isinstance(value, str) else ""
    return ""


def _people(value: str, cap: int = MAX_PEOPLE) -> tuple[tuple[MailPerson, ...], int]:
    """The first ``cap`` distinct addresses of a header, and how many more it names."""
    found: list[MailPerson] = []
    seen: set[str] = set()
    more = 0
    try:
        pairs = getaddresses([value[:HEADER_CAP]]) if value else []
    except (TypeError, ValueError, IndexError):
        pairs = []
    for name, address in pairs:
        plain = email_address(address)
        if plain and plain.casefold() not in seen:
            seen.add(plain.casefold())
            if len(found) < cap:
                found.append(MailPerson(plain, clean_line(name, 60)))
            else:
                more += 1
    if value and len(value) > HEADER_CAP:   # past the part parsed: about one more per "@"
        more = max(more, value.count("@") - len(found))
    return tuple(found), more


def _decode(data: Any, charset: str) -> str:
    if not isinstance(data, str) or not data:
        return ""
    try:
        raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (binascii.Error, ValueError):
        return ""
    raw = raw[:PART_CAP]
    try:
        return raw.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _charset(headers: Any) -> str:
    match = re.search(r"charset\s*=\s*\"?([A-Za-z0-9_.:-]{1,40})", _header(headers, "content-type"))
    return match.group(1) if match else "utf-8"


def _parts(payload: Any, depth: int = 0) -> Iterable[dict]:
    if not isinstance(payload, dict) or depth > 12:
        return
    yield payload
    for part in payload.get("parts") or ():
        yield from _parts(part, depth + 1)


def _is_attachment(part: Mapping[str, Any]) -> bool:
    disposition = _header(part.get("headers"), "content-disposition").casefold()
    return bool(part.get("filename")) or disposition.startswith("attachment")


def message_text(payload: Any) -> str:
    """The readable text of one message payload: its first text/plain part (never an attachment),
    else its first text/html part made plain; quoted history and signatures removed."""
    plain = html_part = None
    for part in _parts(payload):
        mime = str(part.get("mimeType") or "").casefold()
        body = part.get("body") if isinstance(part.get("body"), dict) else {}
        if _is_attachment(part) or not body.get("data"):
            continue
        if mime == "text/plain" and plain is None:
            plain = _decode(body.get("data"), _charset(part.get("headers")))
        elif mime == "text/html" and html_part is None:
            html_part = _decode(body.get("data"), _charset(part.get("headers")))
    if plain and plain.strip():
        return strip_quoted(plain)
    if html_part:
        return strip_quoted(html_to_text(html_part))
    return ""


def html_to_text(text: str) -> str:
    """HTML as plain text: no scripts, styles, comments or tags; the quoted history (a blockquote,
    Gmail's gmail_quote, Outlook's reply header) and everything after it dropped. One pass with
    str.find (linear in the input, whatever it holds: an unclosed comment or script ends the text)."""
    text = text[:PART_CAP]
    lower = text.lower()
    out: list[str] = []
    pos, size = 0, len(text)
    while pos < size:
        start = text.find("<", pos)
        if start < 0:
            out.append(text[pos:])
            break
        out.append(text[pos:start])
        if lower.startswith("<!--", start):
            close = lower.find("-->", start + 4)
            if close < 0:
                break
            out.append(" ")
            pos = close + 3
            continue
        end = text.find(">", start + 1)
        if end < 0:
            out.append(text[start:])
            break
        tag = lower[start + 1:end]
        closing = tag.startswith("/")
        match = _TAG_NAME_RE.match(tag[1:] if closing else tag)
        name = match.group(0) if match else ""
        if not closing and name in _DROP_BLOCKS:
            close = lower.find("</" + name, end + 1)
            if close < 0:
                break
            after = lower.find(">", close)
            out.append(" ")
            pos = size if after < 0 else after + 1
            continue
        if (not closing and name == "blockquote") or _HTML_QUOTE_ATTR_RE.search(tag):
            break   # the quoted history starts here
        if not closing and name == "li":
            out.append("\n- ")
        elif name == "br" or (closing and name in _BREAK_TAGS):
            out.append("\n")
        else:
            out.append(" ")
        pos = end + 1
    text = html.unescape("".join(out)[:HTML_TEXT_CAP]).replace("\u00a0", " ")
    return "\n".join(" ".join(line.split()) for line in text.splitlines())


def strip_quoted(text: str) -> str:
    """``text`` up to the quoted history ("On <date>, <name> wrote:", "-----Original Message-----",
    an Outlook "From: ... Sent: ..." block) or the signature ("-- "), without ">" lines, invisible
    characters or runs of blank lines."""
    lines = drop_format(text.replace("\r\n", "\n").replace("\r", "\n")).replace("\t", " ").split("\n")
    kept: list[str] = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        joined = f"{stripped} {lines[index + 1].strip()}" if index + 1 < len(lines) else stripped
        if _ON_WROTE_RE.match(stripped) or (_ON_START_RE.match(stripped) and _ON_WROTE_RE.match(joined)):
            break
        if _ORIGINAL_RE.match(stripped):
            break
        following = lines[index + 1:index + 4]
        if _FROM_LINE_RE.match(stripped) and any(_SENT_LINE_RE.match(after.strip()) for after in following):
            break
        if line.rstrip() in ("--", "-- "):
            break
        if stripped.startswith(">"):
            continue
        kept.append(_CONTROL_RE.sub("", line.rstrip()))
    out: list[str] = []
    for line in kept:
        if not line.strip() and (not out or not out[-1].strip()):
            continue
        out.append(line)
    return "\n".join(out).strip()


def clean_line(text: Any, cap: int) -> str:
    """One line of header text: invisible and control characters removed, spaces collapsed, cut."""
    if not isinstance(text, str):
        return ""
    text = " ".join(_CONTROL_RE.sub(" ", drop_format(text)).split())
    return text if len(text) <= cap else text[:cap - 3] + "..."


def subject_line(subject: Any, cap: int) -> str:
    """A subject as one line of at most ``cap`` characters. The line ends before a code or a card number that
    the cut would split: its first half would not be recognised where a row's subject is scrubbed for Claude."""
    from ..desktop import guard   # here: guard is a large module that a scan seldom needs
    whole = clean_line(subject, 2_000)
    line = clean_line(whole, cap)
    if line == whole:
        return line
    scrubbed, count = guard.scrub_secrets(whole)
    if count <= guard.scrub_secrets(line)[1]:
        return line
    return os.path.commonprefix([line, scrubbed])[:cap - 3].rstrip() + "..."


def auto_submitted(value: str) -> bool:
    """An Auto-Submitted header that is present and not "no" (RFC 3834: an auto-reply, an RSVP Gmail
    sent from an invitation, a notification)."""
    word = str(value or "").strip().split(";", 1)[0].strip().casefold()
    return bool(word) and word != "no"


def list_mail(list_id: str, unsubscribe: str, precedence: str) -> bool:
    """Mailing-list or bulk mail: a List-Id or List-Unsubscribe header, or Precedence bulk, list or junk."""
    if str(list_id or "").strip() or str(unsubscribe or "").strip():
        return True
    return str(precedence or "").strip().casefold() in ("bulk", "list", "junk")


def _list_header(headers: Any) -> Any:
    """The message's List-Unsubscribe reading (unsubscribe.read_headers), None when it has no such header or one that
    can't be read (never raises: the thread, the standing watch and the agent's search go on without it)."""
    try:
        from ..unsubscribe import read_headers

        header = read_headers(headers)
    except Exception:  # noqa: BLE001 - nothing offered; the message reads as ever
        return None
    return header if header.present else None


def thread_from_api(data: Any, account: str) -> MailThread | None:
    """A users.threads.get answer (format=full) -> MailThread (messages oldest first), None when it
    is not one. Only From, To, Cc, Reply-To, Subject and Message-ID headers are kept."""
    if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not _GMAIL_ID_RE.fullmatch(data["id"]):
        return None
    items: list[tuple[datetime | None, dict]] = []
    for item in data.get("messages") or ():
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not _GMAIL_ID_RE.fullmatch(item["id"]):
            continue
        labels = item.get("labelIds") if isinstance(item.get("labelIds"), list) else []
        if "DRAFT" in labels or "SPAM" in labels or "TRASH" in labels:
            continue
        sent_at = None
        try:
            sent_at = datetime.fromtimestamp(int(item.get("internalDate")) / 1000, tz=timezone.utc)
        except (TypeError, ValueError, OverflowError, OSError):
            pass
        items.append((sent_at, item))
    if not items:
        return None
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    items.sort(key=lambda pair: pair[0] or oldest)
    left_out = max(0, len(items) - MAX_MESSAGES)   # only the newest are read at all
    messages: list[MailMessage] = []
    for sent_at, item in items[left_out:]:
        payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        headers = payload.get("headers")
        msgid = _header(headers, "message-id").strip()
        match = _MSGID_RE.fullmatch(msgid) if msgid else None
        senders, _ = _people(_header(headers, "from"), 1)
        to, to_more = _people(_header(headers, "to"))
        cc, cc_more = _people(_header(headers, "cc"))
        reply_to, _ = _people(_header(headers, "reply-to"), MAX_REPLY_TO)
        labels = item.get("labelIds") if isinstance(item.get("labelIds"), list) else []
        messages.append(MailMessage(
            gmail_id=item["id"], message_id=msgid.strip("<>") if match else "",
            sender=senders[0] if senders else None, to=to, cc=cc, reply_to=reply_to, sent_at=sent_at,
            subject=subject_line(_header(headers, "subject"), 200), text=message_text(payload),
            to_more=to_more, cc_more=cc_more, labels=frozenset(label for label in labels if isinstance(label, str)),
            auto=auto_submitted(_header(headers, "auto-submitted")),
            listy=list_mail(_header(headers, "list-id"), _header(headers, "list-unsubscribe"),
                            _header(headers, "precedence")),
            unsubscribe=_list_header(headers)))
    subject = next((message.subject for message in reversed(messages) if message.subject), "")
    return MailThread(account, data["id"], subject, tuple(messages), left_out=left_out)


def _cut(text: str, cap: int) -> tuple[str, bool]:
    if len(text) <= cap:
        return text, False
    keep = max(0, cap - len(CUT_MARK))
    return text[:keep].rstrip() + CUT_MARK, True


def trim_threads(threads: Sequence[MailThread], *, max_threads: int = MAX_THREADS, max_chars: int = MAX_MAIL_CHARS,
                 newest_chars: int = NEWEST_CHARS, older_chars: int = OLDER_CHARS,
                 max_messages: int = MAX_MESSAGES) -> list[MailThread]:
    """At most ``max_threads`` threads within ``max_chars`` characters of text in all: each thread
    gets an equal share; its newest message keeps up to ``newest_chars`` of it, each older one up to
    ``older_chars``, newest first; what does not fit is left out (counted in ``left_out``)."""
    chosen = list(threads[:max_threads])
    if not chosen:
        return []
    share = max_chars // len(chosen)
    trimmed: list[MailThread] = []
    for thread in chosen:
        newest_first = list(reversed(thread.messages))
        kept: list[MailMessage] = []
        left = share
        left_out = thread.left_out + max(0, len(newest_first) - max_messages)
        for index, message in enumerate(newest_first[:max_messages]):
            cap = min(newest_chars if index == 0 else older_chars, left)
            if index > 0 and cap < min(120, len(message.text) or 120):
                left_out += 1
                continue
            text, cut = _cut(message.text, max(cap, 0))
            kept.append(replace(message, text=text, cut=cut or message.cut))
            left -= len(text)
        trimmed.append(replace(thread, messages=tuple(reversed(kept)), left_out=left_out))
    return trimmed


def _earlier_senders(thread: MailThread) -> tuple[MailPerson, ...]:
    """The people who wrote the messages of ``thread`` other than its newest, by address, once each, newest first,
    without the newest message's own sender and without the thread's earlier digest line's."""
    newest = thread.messages[-1].sender if thread.messages else None
    seen = {newest.email.casefold()} if newest is not None and newest.email else set()
    people: list[MailPerson] = []
    for message in reversed(thread.messages[:-1]):
        person = message.sender
        if person is None or not person.email or person.email.casefold() in seen:
            continue
        seen.add(person.email.casefold())
        people.append(person)
    for person in thread.earlier_senders:
        if person.email and person.email.casefold() not in seen:
            seen.add(person.email.casefold())
            people.append(person)
    return tuple(people[:MAX_PEOPLE])


def digest_threads(threads: Sequence[MailThread], *, max_threads: int = MAX_READ_THREADS,
                   newest_chars: int = DIGEST_CHARS) -> list[MailThread]:
    """A compact digest of at most ``max_threads`` threads, in the order given (the planner's merge order: people's
    mail first, then automatic mail; context.fit_mail leaves out the last ones first): each keeps its headers (From,
    To, Cc, Date and the subject), only its newest message cut to ``newest_chars`` (CUT_MARK at its end), and who wrote
    its other messages (``earlier_senders``); those other messages count in ``left_out``."""
    digest: list[MailThread] = []
    for thread in [thread for thread in threads if thread.messages][:max_threads]:
        newest = thread.messages[-1]
        text, cut = _cut(newest.text, newest_chars)
        digest.append(replace(thread, messages=(replace(newest, text=text, cut=cut or newest.cut),),
                              left_out=thread.left_out + len(thread.messages) - 1,
                              earlier_senders=_earlier_senders(thread)))
    return digest


def select_threads(threads: Sequence[MailThread]) -> list[MailThread]:
    """``threads`` as the planner gets them: the first MAX_THREADS in today's full text (trim_threads), every other one
    a digest (digest_threads), in the order given; as many as MAX_THREADS or fewer are all full text."""
    first = trim_threads(threads[:MAX_THREADS])
    return first + digest_threads(threads[MAX_THREADS:])


# --------------------------------------------------------------------------
# Briefing threads a request clearly names
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class ThreadRef:
    account: str
    thread_id: str
    score: int


def _words(text: str) -> set[str]:
    return {word for word in re.findall(r"[^\W_]{3,}", text.casefold())}


def _named(raw: str) -> list[tuple[str, str]]:
    """(name, address) pairs written in a line's to= / cc= ("Ana Lima <ana@example.edu>")."""
    pairs: list[tuple[str, str]] = []
    for match in _FIELD_RE.finditer(raw or ""):
        for name, address in _NAME_RE.findall(match.group(2)):
            pairs.append((" ".join(name.split()).strip("\"' "), address.strip()))
    return pairs


def briefing_threads(command: str, pending: Sequence[ProposedAction], readable: Collection[str],
                     *, limit: int = MAX_THREADS) -> list[ThreadRef]:
    """The briefing Reply cards (on accounts in ``readable``) that ``command`` clearly names, best
    first: it names a recipient's address or first name, or several words of the subject, and says
    it is about mail (or names the card even more clearly)."""
    words = _words(command)
    folded = command.casefold()
    mail_words = bool(_MAIL_WORDS_RE.search(command))
    found: list[ThreadRef] = []
    seen: set[tuple[str, str]] = set()
    for action in pending:
        if action.kind != REPLY or action.error or not action.structured or action.account not in readable:
            continue
        thread = action.field("thread")
        if not thread or (action.account, thread) in seen:
            continue
        score = 0
        if any(address.casefold() in folded for address in action.mail_recipients()):
            score += 3
        names = {name.split()[0].casefold() for name, _ in _named(action.raw) if name and len(name.split()[0]) >= 3}
        if names & words:
            score += 2
        subject = _words(re.sub(r"^\s*(?:(?:re|fwd?|aw)\s*:\s*)+", "", action.title, flags=re.IGNORECASE))
        overlap = {word for word in subject & words if len(word) >= 4 and word not in _STOPWORDS}
        score += len(overlap)
        if score >= 3 or (score >= 2 and mail_words):
            seen.add((action.account, thread))
            found.append(ThreadRef(action.account, thread, score))
    found.sort(key=lambda ref: -ref.score)
    return found[:limit]


def thread_ids_seen(threads: Iterable[MailThread]) -> set[tuple[str, str]]:
    return {(thread.account, thread.thread_id) for thread in threads}
