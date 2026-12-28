"""Proof of done: a task may say "done" only when Jarvis's own records of it show so. No Qt, no model, nothing logged.

    Proof(goal)                      one task's records, kept in memory while it runs
        owner_said(words)            the owner typed something more: their task may have changed
        ran(tool, args, result, asked=)   what a call came to; ``asked``: the firewall stopped it, on a card or for good
        files_changed(count)         the owner clicked a file card and its batch did this many rows
        sent()                       the owner clicked Send and the page went
        missing(summary, outputs, folder)   what the records don't show, in Jarvis's fixed words; () when they bear it out

Called for outcome "done" alone: "partial" and "failed" are honest ends and pass untouched (agent.runner). A "done" that
is not borne out goes back to the model once with what is missing (SENT_BACK); a second one ends as partly done, with
Jarvis's words before the report's (MARKED_PARTIAL).

What counts is what Jarvis did or saw: a tool that came back without an error, a page that is no captcha or consent wall,
a file that is in the folder with something in it, a card that was made, a click's batch, a send that went. Not the plan,
not a spoken line, not a question. The model's report is read only for what it claims, never as a sign that it is so.

    1. Something was done at all.
    2. What the owner's request plainly asks for was made: a file; a reply, an event, a to-do, an answer to an
       invitation or a moved meeting on a card; files moved; the PC's volume, timer and so on; a page at each address
       they typed. Read from the request alone, a clause at a time, and only when it opens with the verb and names where
       it goes ("on my calendar"). A clause with a condition or a "don't" in its sentence asks for nothing here, nor does
       anything they pasted (_spoken), nor any of it once the owner typed more. Words that only lead in to the request
       ("Quick task: ...", "Do two things for me: ...") are left out first (_own). A file they name is asked for where the
       words can only mean that it goes there ("to breeds.txt"); where they could as well mean one to read ("the list in
       breeds.txt"), it need only stand somewhere in the records.
    3. What the report says Jarvis did has a record of its kind: "I sent the reply", "Moved the letter to Documents",
       "I saved it in x.md", "The list is in x.md". Only a deed of his own with its object right after it: "Ordered by price", "Sent by Sam" and
       "I haven't sent it" say no such thing. Its links: one of them at least was seen or opened.
    4. What was read or written is about what they asked: a word of the request stands in it. A file may share its words
       with what was read instead. A real file about something else proves nothing.

The honest limit: this matches words and kinds, not meaning. It can't tell a wrong answer from a right one, nor two of
three things done from three. It errs to letting an honest report by: a rule that isn't sure asks for nothing, and what
can be written with no source (a poem, an explanation, a summary of a text they pasted) needs none.
Where the words after a ':' or a line break may be a pasted text or the request going on, nothing is asked for: a report
that names no file ("I saved them") passes there, and one that says where the file is does not (_names_after).
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .. import actions
from ..actions import link_host
from ..desktop.guard import SECRET_MARK
from .repeats import untrusted_text
from .sites import site_of
from .tools import TIER_END, TIER_SHOW, TIER_WAIT, Tool, ToolResult
from .web import WALL_NOTE, owner_addresses

# What the records don't show, in words both the model and the owner read.
M_NOTHING = "anything done in this task"
M_FILE = "a file written for this"
M_EMPTY_FILE = "anything in the file it names"
M_NAMED_FILE = "a file the report names"
M_ASKED_FILE = "the file you named"
M_MAIL = "an email or a reply put on a card"
M_EVENT = "an event put on a card"
M_TODO = "a to-do or a reminder"
M_RSVP = "an answer to an invitation put on a card"
M_MOVE = "a meeting's change put on a card"
M_FILES = "any of your files changed"
M_PC = "that change on the PC"
M_OPEN = "anything opened"
M_SITE = "the site you named being read or opened"
M_SENT = "anything sent"
M_SOURCE = "a page at an address the report names"
M_ABOUT = "anything read or written that matches the request"
MISSING_MAX = 4                       # named at most

SENT_BACK = ("Not recorded as done: Jarvis's own records of this task don't show {what}. If it was not done, or could not "
             "be, call finish again with outcome partial or failed and say so plainly: that is a good answer. If the report "
             "says something was done that was not, correct it. Only if there is real work left that you can still do, do it "
             "first. Never make a file, a card or a visit just to have something to show.")
MARKED_PARTIAL = "I've marked this as partly done, because my records don't show {what}. Its own report: "

_MAIL = frozenset({actions.REPLY, actions.EMAIL})
_EVENT = frozenset({actions.CALENDAR, actions.MOVE})
_TODO = frozenset({actions.TODO, actions.CALENDAR})
_RSVP = frozenset({actions.RSVP})
_MOVE = frozenset({actions.MOVE, actions.CANCEL, actions.CALENDAR})
_PC, _OPENED, _FILES, _SENT = "pc", "opened", "files", "sent"       # records that are no card's kind

# The owner's own things: what a task found there, or did not, is about them.
_PRIVATE = frozenset({"calendar_find", "contacts_find", "memory_read", "conversation_read", "mail_search", "mail_read",
                      "files_find", "files_list", "file_read"})
# Words of any request: they say what to do or how, not what it is about.
_GENERIC = frozenset("""
the and for are was were been has have had this that these those with without from into onto your you our their they them
his her him she its it's who whom what when where which why how can could would should will shall may might must not but
all any each every some many much more most other another same such than then there here now also just only very too out
off over under about after before again between both through during against while because until per via
please jarvis want need like make made find look search check see show tell give get read write create draft send save put
add set use using compare list summarise summarize summary explain describe research report file files page pages document
table short brief quick simple nice good best top new latest recent current one two three four five six seven eight nine
ten first second third few several number name names named word words line lines thing things something anything everything
website site www com org net web online internet link links source sources fact facts info information detail details result results answer
question let know help work working task job done finish open close start stop turn keep into called format section html
monday tuesday wednesday thursday friday saturday sunday weekend january february march april may june july august
september october november december morning afternoon evening night tonight yesterday week month year hour minute date
markdown text csv json folder sure able way ways time times day days today tomorrow well known include including plus
""".split())
_WORD_RE = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)?")
_LINK_RE = re.compile(r"https?://[^\s<>\"'|)\]]+", re.IGNORECASE)
_KINDS = r"(?:md|txt|csv|tsv|json|html?|css|svg|xml|ya?ml|log)"
_NAME_RE = re.compile(rf"(?<![\w-])[\w-]{{1,100}}\.{_KINDS}\b(?!\.\w)", re.IGNORECASE)      # (bounded: a long run costs no time)
_DOC_KINDS = r"(?:pdf|docx?|xlsx?)"       # ... never written by a task, but found and read
_ANY_NAME_RE = re.compile(rf"(?<![\w-])[\w-]{{1,100}}\.(?:{_KINDS}|{_DOC_KINDS})\b(?!\.\w)", re.IGNORECASE)
_LINK_TAIL = ".,;:!?*`_'\"\u2019\u201d"
TEXT_READ_CAP = 100_000               # characters of one result looked at
STEM_CAP = 7

_SENTENCE_RE = re.compile(r"(?<=[.!?;:])\s+|\n+")
_CLAUSE_RE = re.compile(r",\s*|\s+(?:and\s+then|and|then|plus)\s+|\s+-\s+", re.IGNORECASE)
_LEAD_RE = re.compile(r"^(?:(?:please|then|and|also|next|finally|now|jarvis|ok|okay|hey|can you|could you|would you|will you|"
                      r"i want you to|i'd like you to|i need you to|go and|kindly)\b[\s,]*)+", re.IGNORECASE)
# A condition voids its sentence; a choice ("X or Y") voids its own clause, and a sentence that opens with a "don't" asks for
# nothing. ("Reply to Sam and tell him I don't have time": that "don't" is the reply's.)
_UNSURE_RE = re.compile(r"\b(?:if|unless|otherwise|in case|maybe|perhaps|instead|except|avoid|rather than|any)\b"
                        r"|^(?:please\s+)?(?:don'?t|don\u2019t|do\s+not|never)\b|,\s*or\b", re.IGNORECASE)
_TELLS_RE = re.compile(r"\b(?:that|saying|say|telling|tell\s+(?:him|her|them))\b", re.IGNORECASE)       # ... what follows is the message's own
_CHOICE_RE = re.compile(r"\b(?:or|don'?t|don\u2019t|do\s+not|never|no\s+need\s+to\s+(?:put|turn|save|write|make|store|export|create)|without(?!\s+(?:asking|waiting|checking|delay)))\b"
                        r"|(?:^|\bbut\s+)not\s+(?:in|into|to|as)\b", re.IGNORECASE)

_FILE_NOUN = r"(?:file|csv|html|markdown|spreadsheet|document|web\s?page|webpage)"
_NAMED = rf"[\w-]{{1,100}}\.{_KINDS}\b"
_ANY_NAMED = rf"[\w-]{{1,100}}\.(?:{_KINDS}|{_DOC_KINDS})\b"
_PREPS = r"(?:and|or|of|for|from|about|to|with|in|on|copy|zip|what|that|which|called|named|\w+ing)"
_GAP = rf"(?:(?!{_PREPS}\b)[\w'\u2019-]+\s+){{0,4}}"             # up to four words of a noun's own: "a short polite"
_BETWEEN = r"(?:(?!\b(?:of|about|from|what|what's|is|are)\b).)*?"      # ... the file named after these is one to read
_WRITES = r"(?:write|create|make|save|build|export|produce|generate|compile|draft|put\s+together)"
_PUTS = r"(?:write|save|put|store|export|compile|collect)"
_FILE_ASK_RE = re.compile(
    rf"^{_WRITES}\s+(?:me\s+|us\s+|up\s+)*an?\s+{_GAP}{_FILE_NOUN}\b(?!\s+(?:summary|list|review)\b)"
    rf"|^(?:{_WRITES}|{_PUTS})\b.*\b(?:in|as|into|to)\s+an?\s+{_GAP}{_FILE_NOUN}(?=$|\s+(?:called|named|with|for)\b)"
    rf"|^{_PUTS}\b{_BETWEEN}\b(?:in|as|into|to)\s+an?\s+{_GAP}{_FILE_NOUN}\b"
    rf"|^(?:{_WRITES}|compare|summari[sz]e|list|turn)\b{_BETWEEN}\b(?:as|into)\s+an?\s+{_GAP}{_FILE_NOUN}\b"
    rf"|^(?:write|create|make|draft|generate|produce|build)\s+(?:me\s+|us\s+|up\s+)*(?:an?|the|my|our|this)\s+"
    rf"(?:(?!(?:of|for|from|about|to|with|in|on|using|the|my|that|which|and|or|called|named)\b)[\w'\u2019-]+\s+){{0,4}}(?:called|named)\s+{_NAMED}",
    re.IGNORECASE)
# The same with the file's own name, where the words before it may hold an "of" or an "about": "a list of dogs to dogs.txt".
_SAVES_RE = re.compile(rf"^(?:{_WRITES}|{_PUTS}|copy|add|append|list|summari[sz]e|compare|turn)\b", re.IGNORECASE)
_PUTS_TO_RE = re.compile(r"^(?:save|write|put|store|export|copy|add|append)\b(?!\s+together\b)", re.IGNORECASE)      # "to" is where it goes
_PUTS_IN_RE = re.compile(r"^(?:save|put|store)\b(?!.*\b(?:together|of|about|from|what|what's|is|are)\b)", re.IGNORECASE)     # "in" is where it goes
_VERB_RE = re.compile(r"^(?:read|open|find|look|check|search|show|tell|give|send|e-?mail|reply|respond|remind|schedule|book|move|"
                      r"rename|delete|set|play|go|visit|get|let|ask|explain)\b", re.IGNORECASE)          # ... another request opens here
_LISTS_RE = re.compile(rf"^(?:list|summari[sz]e|{_WRITES}\s+(?:me\s+|us\s+|up\s+)*an?\s+(?:[\w-]+\s+){{0,3}}?(?:list|table|summary|report|note|log|index|"
                       r"comparison|overview))\b", re.IGNORECASE)
_PLACE_RE = re.compile(rf"\b(to|into|as|in|inside)\s+(?:(?:an?|the|my|new|text|file|called|named)\s+){{0,5}}[\"'`\u2018\u201c(]?"
                       rf"(?:[\w~.:-]{{1,60}}[\\/]){{0,6}}({_ANY_NAMED})(?!['\u2019]s\b|\.\w)", re.IGNORECASE)
# A file named so must stand somewhere in the records, but only where the request opens with a verb that makes something:
# "jot it down into bio.md", "give me a guide called calc.md". Any other opening ("I have a file called ...", "Did Sam send me
# ...", "Find ...") talks of a file or looks for one, in more ways than a list of them could hold, and asks for nothing.
_CALLED_RE = re.compile(rf"\b(into|called|named|save(?:\s+(?:it|them|that|this))?\s+as)\s+(?:(?:an?|the|my|new|text|file)\s+){{0,4}}"
                        rf"[\"'`\u2018\u201c(]?(?:[\w~.:-]{{1,60}}[\\/]){{0,6}}({_NAMED})(?!['\u2019]s\b|\.\w)", re.IGNORECASE)
_NOTES_DOWN = r"(?:(?:jot|type|dump|log)|(?:note|record)(?!\s+that\b))"
_MAKES_RE = re.compile(
    rf"^(?:(?:{_WRITES}|{_PUTS}|{_NOTES_DOWN}|copy|add|append|list|summari[sz]e|compare|turn|convert|transform|merge|combine|consolidate|gather|"
    r"organi[sz]e|sort|tidy|clean|distil+|condense|boil|extract|pull(?!\s+up\b)|split|translate|rewrite|reformat|format|prepare|assemble|transcribe|"
    r"outline|sketch|plan|design|develop|collate|arrange|group|expand|shorten|shrink|trim|scrape|render|brainstorm|draw|break|bundle|paste|"
    r"capture|document|digest|reduce|(?:open|start|begin|set\s+up)\s+(?:me\s+|us\s+)?an?\s+(?:new|blank|empty))\b"
    rf"|(?:get|bring)\s+(?!up\b|(?:me\s+|us\s+)?an?\s+{_FILE_NOUN}\b)|(?:give|hand|i\s+(?:want|need)|i(?:['\u2019]d|\s+would)\s+like)\s+"
    r"(?!to\b|(?:some\s+)?help\b))", re.IGNORECASE)
# "I need a list of five dog breeds saved to breeds.txt": the thing itself is wanted there.
_SAVED_TO_RE = re.compile(rf"^(?:give|hand|get|bring|i\s+(?:want|need)|i(?:['\u2019]d|\s+would)\s+like)\s+(?:(?:me|us)\s+)?"
                          r"(?:an?|some|one|two|three|four|five|six|seven|eight|nine|ten|\d{1,3})\s+"
                          r"(?:(?!(?:that|which|who|to|how|why|what|when|where|whether|if|for|the|my|our|your|his|her|their|app|tool|way|copy|from|in)\b)[\w'\u2019-]+\s+){1,12}?"
                          rf"(?:saved|written|stored|put|exported|typed\s+up)\s+(to|in|into|as)\s+(?:(?:an?|new|text|file|called|named)\s+){{0,4}}[\"'`\u2018\u201c(]?"
                          rf"(?:[\w~.:-]{{1,60}}[\\/]){{0,6}}({_NAMED})(?!['\u2019]s\b|\.\w)", re.IGNORECASE)
_NOTES_IN_RE = re.compile(rf"^{_NOTES_DOWN}\b.*\b(in|to|as)\s+(?:(?:an?|the|my|new|text|file)\s+){{0,4}}[\"'`\u2018\u201c(]?({_NAMED})(?!['\u2019]s\b|\.\w)",
                          re.IGNORECASE)
_MAKES_IT_RE = re.compile(rf"^{_WRITES}\s+(?:me\s+|us\s+|up\s+)?(?:an?\s+)?(?:new\s+)?(?=[\w-])()({_NAMED})(?!['\u2019]s\b|\.\w)", re.IGNORECASE)      # "create x.csv with ..."
# ... nor one that is there already ("from the file called x.csv", "ideas for a file called x.md"), or that someone filled.
_SHEET = r"(?:files?|sheets?|spreadsheets?|docs?|documents?|pages?|notes?|csvs?|folders?)"
_THERE_RE = re.compile(r"\b(?:the|my|our|your|his|her|their|its|this|that|\w+['\u2019]s)\s+(?:(?!(?:an?|one|in|into|as|to)\b)[\w-]+\s+){0,3}$"
                       rf"|\b(?:for|about|of|from|with|by|on)\s+an?\s+(?:[\w-]+\s+){{0,2}}?{_SHEET}\s+$", re.IGNORECASE)
_A_SHEET_RE = re.compile(rf"\b{_SHEET}\s+$", re.IGNORECASE)
_FILLED_RE = re.compile(r"\b(?:put|puts|went|go|goes|feeds?|fed)\s*$", re.IGNORECASE)
_HOW_TO_RE = re.compile(r"\bhow\s+(?:to|do|can|i)\b|\bways?\s+(?:to|of|for)\b|\b(?:help|tips?|advice|pointers|guidance|instructions|steps)\s+"
                        r"(?:on|for|to|with|about|\w+ing)\b", re.IGNORECASE)
_IN_ONE_RE = re.compile(r"\bin(?:to)?\s+an?\s+(?:[\w-]+\s+){0,2}$", re.IGNORECASE)      # "... in a file called x.md": where it goes, whatever it is
# What a message to someone is to say, or what they are to be reminded of: no file named in the rest of that sentence is the
# task's own, up to a ", then".
_THEN_RE = re.compile(r"(?:,\s*|\s+)(?:and\s+)?then\s+", re.IGNORECASE)
_REMINDS_RE = re.compile(r"^remind\s+(?:me|us)\b", re.IGNORECASE)
_A_NEW_RE = re.compile(rf"^(?:{_WRITES}|{_PUTS})\s+(?:me\s+)?an?\s.*{_NAMED}", re.IGNORECASE)      # "remind me to call Sam and save a list to x.md"
_SAYING = r"(?:say|saying|says|tell|telling|ask|asking|letting|reminding|explaining\s+that)"
_SAYS_RE = re.compile(rf"^(?:(?:e-?mail|reply|respond|message|text)\s+(?!me\b|us\b|(?:to\s+)?(?:the|that|this|my)\s+(?:[\w-]+\s+)?(?:e-?mail|mail|"
                      rf"message|note|letter|text)\s+(?:that|which)\b).*\b(?:that|{_SAYING})\b"
                      rf"|(?:write|draft|prepare|compose|send)\s+(?!me\b|us\b)(?:to\b|{_GAP}(?:message|note|letter|text|e-?mail|mail|reply|response)\b).*\b{_SAYING}\b"
                      r"|say\b|(?:tell|ask|remind)\s+(?!me\b|us\b)|let\s+(?!me\b|us\b)[\w'\u2019-]+\s+know\b|remind\s+(?:me|us)\s+(?:to|that)\b)", re.IGNORECASE)
# ... "changes to notes.md", "compared to notes.md", "what I put into notes.md": that one is read, or it can't be told.
_TIED_RE = re.compile(r"\b(?:\w+ed|chang\w+|edits?|updates?|fix\w*|improve\w+|corrections?|suggestions?|objections?|feedback|"
                      r"contribut\w+|amend\w+|additions?|answers?|solutions?|comments?|reactions?|exceptions?|access|links?|guide|introduction|intro|"
                      r"references?|repl\w+|responses?|similar|relating|relat\w+|according|compar\w+|close|next|key|alternatives?|appendix|"
                      r"sent|went|go|goes|put|puts|made|belongs?)$", re.IGNORECASE)
# ... the words of a message, or what a program will do: no place of the task's own work.
_ITS_WORDS_RE = re.compile(r"\b(?:saying|telling|tell\s+(?:him|her|them))\b|^(?!save|put|store|export|copy|add|append).*(?:"
                           r"\b(?:message|note|text|letter|post|e-?mail)\s+(?:[\w'\u2019-]+\s+){0,4}?that\b"
                           r"|\b(?:script|code|program|function|macro|formula|regex|prompt)\s+(?:that|which|to|for)\b"
                           r"|\b(?:tool|app|site|website|service|software|program|extension|converter|method)s?\s+(?:that|which|to)\s+(?:can\s+)?"
                           r"(?:turn|convert|export|merge|transform|change|combine)s?\b)", re.IGNORECASE)
# Names that are talked about as often as made: no record of one is held against a task.
_COMMON_FILES = frozenset("""robots.txt llms.txt ads.txt humans.txt security.txt requirements.txt package.json tsconfig.json settings.json
config.json manifest.json index.html sitemap.xml readme.md changelog.md claude.md agents.md style.css styles.css config.yml
config.yaml docker-compose.yml""".split())
_MINE = r"(?:my|the|our|your)\s+(?:[\w-]+\s+)?"
_MAIL_NOUN = r"(?:reply|response|e-?mail|mail)\b(?!\s+(?:summary|list|report|address\w*|threads?)\b)"
_MEETING = r"(?:meeting|call|appointment|event)\b(?!\s+(?:notes?|minutes|files?|agenda|recordings?|documents?|slides)\b)"
_ASKS = (          # (a draft may be a file of the task's own; the first that fits a clause is its ask)
    (re.compile(rf"^(?:draft|write|send|compose|prepare)\s+{_GAP}{_MAIL_NOUN}", re.IGNORECASE), _MAIL | {_SENT, "file"}, M_MAIL),
    (re.compile(r"^(?:reply|respond)\s+to\b", re.IGNORECASE), _MAIL | _RSVP | {_SENT, "file"}, M_MAIL),
    (re.compile(r"^apply\s+(?:to|for)\s+(?!me\b)[\w'\u2019-]", re.IGNORECASE), _MAIL | {_SENT}, M_SENT),
    (_FILE_ASK_RE, frozenset({"file", _FILES}), M_FILE),
    (re.compile(rf"^(?:move|reschedule|cancel|postpone)\s+{_GAP}{_MEETING}", re.IGNORECASE), _MOVE | _MAIL | {_SENT}, M_MOVE),
    (re.compile(r"^(?:move|rename|zip|delete|bin|recycle)\b.*\b(?:files?|folders?|downloads|documents|desktop)\b",
                re.IGNORECASE), frozenset({_FILES}), M_FILES),
    (re.compile(rf"^(?:add|put|schedule|block)\b(?!\s+(?:together|what|up)\b)(?!.*\b(?:table|list|file|summary|report)\b).*"
                rf"\b(?:to|on|in|into)\s+{_MINE}(?:calendar|diary)\b", re.IGNORECASE), _EVENT, M_EVENT),
    (re.compile(rf"^(?:schedule|arrange|set\s+up)\s+(?:an?|the|my)\s+{_GAP}{_MEETING}", re.IGNORECASE),
     _EVENT | _MAIL | {_SENT}, M_EVENT),
    (re.compile(rf"^(?:add|put)\b.*\b(?:to|on)\s+{_MINE}to-?dos?\b|^(?:add|create|make|set)\s+(?:me\s+)?(?:an?|the)\s+"
                rf"{_GAP}(?:to-?do|reminder)\b(?!\s+list)"
                r"|^remind\s+me\b(?!\s+(?:what|who|whose|when|where|why|how|which|whether|of)\b)", re.IGNORECASE),
     _TODO | {_PC}, M_TODO),
    (re.compile(r"^(?:(?:accept|decline)\b.*\b(?:invite|invitation|meeting|event)|rsvp)\b", re.IGNORECASE), _RSVP, M_RSVP),
)
# "Email Sam that ...": a verb only where a sentence opens with it ("check my calendar and email for ..." does not).
_EMAIL_THEM_RE = re.compile(r"^e-?mail\s+(?!(?:threads?|from|about|for|to|in|on|with|inbox|summary|address\w*)\b)[\w.@+'\u2019-]+\s+"
                            r"(?:that|about|to|saying|asking|the|an?|my)\b(?!.*\bsent\b)", re.IGNORECASE)
# What needs no source: it is made up, or worked out from the words themselves. Nothing of the owner's is in it.
_FROM_ITSELF_RE = re.compile(
    r"^(?:(?:write|compose|make\s+up|come\s+up\s+with|think\s+of|suggest|give|tell|draft)\b.{0,60}\b(?:poem|story|song|haiku|"
    r"limerick|joke|toast|speech|slogan|caption|lyrics|riddle|essay|ideas?|tips|names?)\b"
    r"|(?:translate|rewrite|rephrase|shorten|proofread|brainstorm|calculate|explain|why|how\s+(?:do|does|to))\b"
    r"|what(?:'s|\u2019s|\s+is)\s+the\s+difference\s+between\b)", re.IGNORECASE)
_THEIRS_RE = re.compile(r"\b(?:my|our)\s+(?:[\w-]+\s+)?(?:e-?mails?|mail|inbox|calendar|files?|folders?|notes?|downloads|documents|"
                        r"desktop|to-?dos?)\b|https?://|\bwww\.", re.IGNORECASE)
# ... or they gave the text it is about: "Summarise this email: ...".
_POINTS_AT_RE = re.compile(r"^(?:summari[sz]e|shorten|fix|edit|improve|polish|rewrite|reword|simplify|translate|proofread|explain|"
                           r"correct|check|tl;?dr|what\s+(?:does|is)|give\s+me\s+the\s+gist)\b[^.!?\n:]{0,80}\b(?:this|these|the\s+following|below)\b",
                           re.IGNORECASE)
# "Apply to the job, but don't submit it": it is filled in and left for them.
_NOT_SENT_RE = re.compile(r"\b(?:don'?t|don\u2019t|do\s+not|never|without|before|short\s+of)\s+(?:(?:you|i|actually|yet|press(?:ing)?|"
                          r"click(?:ing)?|hit(?:ting)?|the)\s+)*(?:submit(?:ting)?|send(?:ing)?)\b(?!\s+me\b)|\bleave\s+(?:the\s+)?(?:submit|send)"
                          r"|\blet\s+me\s+(?:submit|send|press|click)\b", re.IGNORECASE)
PC_WORDS = 6
SENTENCE_CAP = 600                    # a sentence of a report is read this far
PASTE_WORDS = 5                       # a text they gave with the request is this long at least
_READS_RE = re.compile(r"\b(?:open|read|visit|go|check|look|see|summari[sz]e|compare|find|get|tell|what|use)\b", re.IGNORECASE)
_PASTE_RE = re.compile(r"\n|:(?=\s)|\b(?:this|the following|below)\s+(?:e-?mail|mail|message|text|note|letter|post)\b"
                       r"|\b(?:hi|hello|dear)\s+(?!jarvis\b)\w+\s*,", re.IGNORECASE)
# Words before a ':' (or a dash) that only lead in to the request: the whole of their sentence, and nothing in it names a text, a
# person or a thing ("Reply to Sam: ...", "Here's Sam's plan: ...", "Make a to-do: ..." do not fit). What follows is as much the
# owner's own as if they weren't there. Any other words before a ':' may bring a text in, and then what follows asks for nothing.
_FOR_ME = r"(?:for\s+(?:me|you|us|this|today|tonight|now)|please|now|today|tonight|quickly|right\s+away|at\s+once)"
_COUNT = r"(?:a|an|one|two|three|four|five|six|\d|some|a\s+few|a\s+couple\s+of|another|my|your)"
_SMALL = r"(?:quick|small|little|tiny|short|simple|easy|new|more|next|last|other|different|separate|following)"
_AGENTS = r"(?:background\s+)?(?:agent\s+)?"
_JOB = r"(?:tasks?|jobs?|errands?|favou?rs?|things?)"
_WANTS = (r"(?:(?:here(?:['\u2019]s|\s+is)|this\s+is)\s+)?(?:all\s+|exactly\s+)?what\s+i(?:['\u2019]d\s+like|\s+(?:would\s+like|need|want))"
          r"(?:\s+(?:you\s+to\s+do|done|from\s+you|is|this|these)){0,3}|i\s+(?:need|want)(?:\s+(?:is|this|these|the\s+following))?")
_LEADS_IN_RE = re.compile(
    rf"^(?:(?:hi|hello|hey|ok|okay|jarvis|step\s+\d{{1,2}}|{_WANTS}"
    rf"|(?:(?:here(?:['\u2019]s|\s+(?:is|are))|i\s+have|i['\u2019]ve\s+got)\s+)?{_COUNT}\s+(?:{_SMALL}\s+){{0,2}}{_AGENTS}(?:tasks?|errands?|favou?rs?|things?)"
    rf"|(?:(?:here(?:['\u2019]s|\s+is)|i\s+have|i['\u2019]ve\s+got)\s+)?(?:{_COUNT}\s+)?(?:{_SMALL}\s+){{1,2}}{_AGENTS}{_JOB}"
    rf"|(?:background\s+(?:agent\s+)?|agent\s+)?task"
    rf"|(?:quick|small|another|one\s+more|one\s+quick)\s+(?:one|question)"
    rf"|(?:i\s+(?:need|want)\s+you\s+to\s+)?(?:do|run|start|complete|work\s+on)\s+"
    rf"(?:me\s+)?(?:(?:this|these|it|the\s+following)(?:\s+(?:{_SMALL}\s+){{0,2}}{_AGENTS}{_JOB})?|(?:{_COUNT}\s+){{1,2}}(?:{_SMALL}\s+){{0,2}}{_AGENTS}{_JOB})"
    rf"|make\s+(?:this|it)\s+an?\s+(?:{_SMALL}\s+){{0,2}}(?:background\s+(?:agent\s+)?|agent\s+)task"
    rf"|(?:in|as|use|with)\s+(?:an?\s+|the\s+)?(?:{_SMALL}\s+){{0,2}}(?:background\s+(?:agent\s+)?task|agent\s+task|background\s+agent|background|agent))"
    rf"(?:,?\s+(?:{_FOR_ME}|(?:and\s+)?(?:not\s+)?(?:as|in|with|using|through|on|to|by)\s+(?:(?:an?|the|my|your|its|own|separate|new|private|background|agent|"
    rf"claude|jarvis|workspace|task|tasks|folder|documents|ask|code)\b\s*){{1,6}}(?<!\s))){{0,3}}(?:,\s*|\s+|$)){{1,3}}$", re.IGNORECASE)
# At the very start of what they typed, before anything else: no greeting of a text's.
_HELLO_RE = re.compile(r"^(?:(?:hi|hello|hey|ok|okay)\s+(?:there|again|jarvis)|jarvis)\s*(?:[,!.:](?=\s)|\n)\s*", re.IGNORECASE)
# ... and what follows ends as someone's message does ("Thanks, Sam"): brought in, whatever stands before it.
_SIGNED_RE = re.compile(r"\b(?i:thanks|thank\s+you|regards|cheers|sincerely|best|best\s+wishes|yours)\s*[,.!]?\s+(?:-\s*)?(?!Jarvis\b)[A-Z][\w'\u2019-]*(?:\s+[A-Z][\w'\u2019-]*)?\W*$")
# "New task: email Sam": to be done, or to be put on their list.
_A_TASK_RE = re.compile(r"^\W*(?:(?:hey|hi|hello|jarvis|a|one|my|another|some|here\s+are|here(?:['\u2019]s|\s+is))\b\W*){0,4}(?:(?:new|next)\s+)?tasks?"
                        r"(?:\s+for\s+(?:me|today|tonight|now)|\s+today|\s+tonight)*\W*$", re.IGNORECASE)
# "Save the list to: breeds.txt"
_GOES_TO_RE = re.compile(r"\b(?:save|write|put|store|export|copy|add|append|call|name|turn|make|create)\b[^.!?;:\n]*?\b(?:(?:to|into|in|as)(?:\s+(?:the|an?|my|new|text)){0,3}"
                         r"(?:\s+file)?|called|named)\s*$|\b(?:call|name)\s+(?:it|them|the\s+file)\s*$", re.IGNORECASE)
_NAME_ENDS_RE = re.compile(rf"\s+[\"'`\u2018\u201c(]?(?:[\w~.:-]{{1,60}}[\\/]){{0,6}}{_NAMED}[\"'`\u2019\u201d)]*(?=[.,;!]|\s*$|\s*\n|\s+(?:and|with|then|please)\b)", re.IGNORECASE)
_NAME_NEXT_RE = re.compile(rf"\s+[\"'`\u2018\u201c(]?(?:[\w~.:-]{{1,60}}[\\/]){{0,6}}{_NAMED}", re.IGNORECASE)
_DASHES = ("-", "\u2013", "\u2014")
_DASH_RE = re.compile(r"(?<=\s)[-\u2013\u2014](?=\s)")
_ENDS_RE = re.compile(r"[.!?;:]\s+|\n+")
LEAD_IN_CAP = 160                     # a sentence that leads in is no longer than this
LEAD_INS = 4                          # looked for in one request
_WANTED_THING_RE = re.compile(r"(?:an?|some|one|two|three|four|five|six|seven|eight|nine|ten|\d{1,3})\s", re.IGNORECASE)
# What brings a text in, before a line break or a ':'. A text may also be named by what it is ("My notes: ..."), but so may the work
# itself ("Make me notes on owls: save them to owls.md"): there it is one only when more follows than the request.
_BRINGS_RE = re.compile(r"\b(?:(?<!\bdo\s)(?:this|these)(?!\s+(?:is\s+(?:what|the|my)|morning|afternoon|evening|week|weekend|month|year|summer|winter|spring|autumn|"
                        r"fall|semester|term|time|class|course|project|trip|task)\b)|following|below|attached|above|says?|said|writes|wrote|asks|asked|"
                        r"repl(?:y|ied)|respond|answer|translate|proofread|rewrite|rephrase|reword)\b", re.IGNORECASE)
_TEXT_NOUN = (r"(?:e-?mails?|mails?|messages?|texts?|notes?|letters?|posts?|articles?|transcripts?|paragraphs?|sentences?|passages?|essays?|drafts?|errors?|"
              r"logs?|code|prompts?|quotes?|comments?|reviews?|minutes|recipes?|instructions|assignment|homework|posting|description|question)")
_HERE_IT_IS_RE = re.compile(r"\bhere(?:['\u2019]s|\s+(?:is|are))\b(?!\s+(?:(?:the|my|your|an?|one|another)\s+(?:\w+\s+)?(?:task|thing|deal|request)\b|what\s+(?:i|we)\b))",
                            re.IGNORECASE)
_A_TEXT_RE = re.compile(rf"\b(?:{_TEXT_NOUN}|summari[sz]e|shorten|sent|received|forwarded)\b", re.IGNORECASE)
_OUTPUT_RE = re.compile(r"\b(?:output|destination|file\s?name|save(?:\s+\w+){0,2})\s*$", re.IGNORECASE)
# Where the words after a ':' send their work, wherever in the clause they say so; "Sam saved it to x.md" and "you should save
# it to x.md" tell of a file instead.
_SENDS_RE = re.compile(
    r"^(?:(?:just|first|so|simply|please|then|and|also|now|finally)\s+)*(?:save|write|put|store|export|send|fill|update|stick|drop|copy|add|append|collect|compile|"
    r"saved|written|stored|exported)\b"
    r"|^(?:(?:i|we)\s+(?:need|want)\s+)?(?:an?|some|them|it|all|one|two|three|four|five|six|seven|eight|nine|ten|\d{1,3})\s"
    r"(?:(?!\b(?:is|are|was|were|has|have|had|that|which|who|by|he|she|they)\b).){0,200}?\b(?:saved|written|stored|put|exported)\s+(?:to|in|into|as)\b"
    r"|^(?:i|we)\s+(?:need|want)\s+(?:it|them|that|the\s+\w+)\s+(?:in|as|to)\b", re.IGNORECASE)
_WORK_RE = re.compile(rf"^(?:{_WRITES}|for)\b", re.IGNORECASE)      # "Make me notes on owls", "For my essay": the work, or what it is for
_BULLET_RE = re.compile(r"^(?:[-*\u2022]|\(?\d{1,2}[.)])\s+")
_FIRST_LINKS_RE = re.compile(r"^[\s:]*((?:(?:https?://|www\.)\S+[\s,]*(?:and\s+)?)+)", re.IGNORECASE)     # "Read this page: https://..."

# What a report says Jarvis did: "I sent the reply", "I read it and sent the reply"; and, for its very first sentence alone,
# one that opens so ("Sent the reply to Sam."), for a list of what others did reads just the same. Its object comes right
# after the verb, so what only looks like a deed ("Ordered by price") is none.
_ADVERB = r"(?:(?:also|then|just|now|already|successfully|finally|even|since)\s+)*"
_I = (r"\bI(?:'ve|\u2019ve|\s+have)?\s+(?:(?:(?!\b(?:where|that|who|which|whose|when|not|n't)\b)[^.!?;\n]){1,120}?\band\s+)?" + _ADVERB)
_NAME = r"(?-i:[A-Z])[\w'\u2019-]*"
_OBJECT = (rf"(?:(?:the|your|a|an|it|them|him|her|this|that|these|those|both|all|\d+|one|two|three|four|five)\b|{_NAMED}|"
           rf"[\w-]{{1,100}}\.(?:pdf|docx?|xlsx?|pptx?|png|jpe?g|zip)\b|{_NAME})")


def _claims_of(did: str) -> tuple[tuple[re.Pattern[str], frozenset[str], str], ...]:
    rows = (
        (rf"{did}(?:(?:sent|e-?mailed|submitted)\s+(?:off\s+)?{_OBJECT}|(?:replied\s+to|applied\s+(?:for|to))\s+{_OBJECT})"
         rf"|{_I}(?:booked|bought|posted)\s+{_OBJECT}", {_SENT}, M_SENT),
        (rf"{did}(?:moved|renamed|deleted|recycled|binned|zipped)\s+{_OBJECT}", {_FILES, "file", _SENT} | _MOVE, M_FILES),
        (rf"{_I}(?:set|turned|muted|unmuted|paused|started|lowered|raised)\s+(?:up\s+|down\s+|off\s+|on\s+)?"
         rf"(?:the|your|a)\s+{_GAP}(?:volume|sound|timer|music|focus mode)\b(?!\s+quality)", {_PC}, M_PC),
        (rf"{did}(?:drafted|prepared|proposed|written|wrote)\s+(?:{_NAME}\s+)?(?:an?|the|your|him|her|them)\s+{_GAP}{_MAIL_NOUN}",
         _MAIL | _RSVP | {"file", _SENT}, M_MAIL),
        (rf"{did}(?:added|created|set|made)\s+(?:an?|the|your)\s+{_GAP}(?:to-?do|reminder)\b(?!\s+list)"
         rf"|{did}(?:added|put)\s+{_OBJECT}[^.!?\n]{{0,80}}?\b(?:to|on)\s+{_MINE}to-?dos?\b", _TODO | {_PC, "file"}, M_TODO),
        (rf"{did}(?:added|put)\s+{_OBJECT}[^.!?\n]{{0,80}}?\b(?:to|on|in)\s+{_MINE}calendar\b(?!.*\b(?:table|list)\b)",
         _EVENT | {"file"}, M_EVENT),
        (rf"{_I}(?:scheduled|rescheduled|cancell?ed)\s+{_OBJECT}", _EVENT | _MOVE | _MAIL | {_SENT}, M_EVENT),
        (rf"{_I}(?:accepted|declined)\s+(?:the|your|that|{_NAME})\s+{_GAP}(?:invite|invitation|meeting|event)\b",
         _RSVP | {_SENT}, M_RSVP),
        (rf"{did}(?:saved|wrote|written|created|made)\s+(?:an?|the|your)\s+{_GAP}(?:file|spreadsheet|document)\b"
         rf"|{did}(?:saved|put)\s+{_OBJECT}[^.!?\n]{{0,60}}?\b(?:in|as|to|into)\s+an?\s+{_GAP}(?:file|spreadsheet|document)\b",
         {"file", _FILES}, M_FILE),
        (rf"{did}opened\s+[^.!?\n]{{1,80}}?\bin\s+your\s+(?:own\s+)?(?:browser|chrome)\b", {_OPENED}, M_OPEN),
    )
    return tuple((re.compile(pattern, re.IGNORECASE), frozenset(kinds), words) for pattern, kinds, words in rows)


_CLAIMS, _FIRST_CLAIMS = _claims_of(_I), _claims_of(rf"(?:^|{_I})")
# "The reply has been sent": said of a mail someone else wrote as often, so it counts only where a reply was asked or made.
_REPLY_SENT_RE = re.compile(r"\b(?:reply|response|e-?mail)\s+(?:(?:was|has been|is now)\s+)?(?:already\s+|successfully\s+)?sent\b"
                            r"(?!\s+(?:on|at|from|in|last|this|by)\b)", re.IGNORECASE)
_WROTE_RE = re.compile(rf"{_I}(?:saved|wrote|written|created|made|put)\b", re.IGNORECASE)
# "The list is in breeds.txt": where Jarvis's own work is, said of the file and not of a deed.
_LIES_RE = re.compile(
    r"(?:\b(?:the|your|a|an|my|this|that|full|complete)\s+(?:(?!(?:no|not)\b)[\w'\u2019-]+\s+){0,3}?(?:list|table|summary|comparison|report|write-?up|"
    r"spreadsheet|breakdown|draft|notes|results|poem|story|essay|letter|recipe|itinerary|plan|file)\b[^.!?;\n]{0,80}?\s(?:is|are|was|were|has\s+been|"
    r"have\s+been)|\b(?:it|they|everything|all\s+of\s+it)(?:\s+(?:is|are|was|were|has\s+been|have\s+been)|['\u2019](?:s|re))(?=\s+(?:\w+\s+)?"
    r"(?:saved|written|stored|exported)\b)|^\W*(?=saved\b))"
    r"(?:\s*\b(?:now|all|also|already|both|there|ready|waiting|saved|written|stored|exported|put|it|them|the\s+\w+)\b){0,4}\s+(?:in|at|to|as|into|under)\s+"
    r"(?:(?:your|the|this|its)\s+(?:own\s+)?(?:task(?:['\u2019]s)?\s+)?folder,?\s+(?:as|under)\s+)?(?:(?:the|a|new|file|called|named)\s+){0,4}[*_`(]*(?:[\w~.:-]{1,60}[\\/]){0,6}" + rf"({_ANY_NAMED})", re.IGNORECASE)
_ASKS_HOW_RE = re.compile(r"^(?:(?:tell|show|remind)\s+(?:me|us)\s+|(?:find|look)\s+(?:out|up)\s+)?(?:how|why|what|where|which|who|when|does|do\s+(?:i|you|we|they)|"
                          r"is|are|can|explain)\b", re.IGNORECASE)
# "I saved the list in x.md", "I created x.md": between the deed and a doubtful name stand only what was made and where it went. "I created
# a reminder to save it as x.md", "I wrote a program that saves it to x.md", "I made an event for the x.md deadline" claim no such file.
_FILLS = r"(?:\W|(?:an?|the|your|new|text|csv|markdown|html|json|file|spreadsheet|document|called|named)\b)*$"
_INTO_IT = rf"\b(?:to|in|into|as|under|called|named)\s+{_FILLS}"
_WILL_DO = r"to\s+(?:save|write|put|store|export|copy|send|make|create|add|update)|(?:that|which)\s+(?:saves?|writes?|puts?|stores?|exports?|creates?|reads?|goes?)"
_PUT_THERE_RE = re.compile(rf"^(?:(?:it|up|down)\b|\W)*{_FILLS}"
                           rf"|^(?:(?!\b(?:{_WILL_DO}|that|which|who|say(?:s|ing)|tell(?:s|ing)|explain\w*|describ\w+|about|"
                           r"for\s+the|reminders?|to-?dos?|cards?|events?|repl(?:y|ies)|e-?mails?|programs?|scripts?|code|functions?|instructions)\b).){0,200}"
                           + _INTO_IT, re.IGNORECASE)
_SAVED_THERE_RE = re.compile(rf"^(?:(?!\b(?:{_WILL_DO})\b).){{0,200}}(?:{_INTO_IT}|\(\s*$)", re.IGNORECASE)      # "saved": whatever it was, it is kept there
# "The results are written to x.csv when you run it": so it will be.
_LATER_RE = re.compile(r"\b(?:when|whenever|once|after|if|as\s+soon\s+as|(?:every|each)\s+time)\b[^,.;]{0,60}\b(?:runs?|running|execut\w+|loop|program|script|code|"
                       r"finish\w*|ends?|export\w*|submit\w*|excel)\b", re.IGNORECASE)
_WHEN_YOU_RE = re.compile(r"^when(?:ever)?\s+you(?:['\u2019]re|\s+(?:get|have|can|are|find))\b[^,:]*[,:]\s*", re.IGNORECASE)      # "When you get a chance: ..."
_FINDS_RE = re.compile(r"^(?:find|look|which|who|what(?:['\u2019]s|\s+(?:is|are)))\b(?!.*\b(?:why|how|means?|do|does|happens?|wrong)\b)", re.IGNORECASE)
_ADVICE_RE = re.compile(r"\b(?:should|must|make\s+sure|check\s+that|ensure|can|could|may|might|"
                        r"(?:best|good|better)\s+(?:place|way|name|to))\b", re.IGNORECASE)
_QUOTED_NAME_RE = re.compile(rf"[\"\u201c]({_NAMED})[\"\u201d]", re.IGNORECASE)
_QUOTED_PLACE_RE = re.compile(rf"[\"\u201c]((?:(?!\s(?:to|as|in|into)\s)[^\"\u201c\u201d\n]){{1,120}}?\.(?:{_KINDS}|{_DOC_KINDS}))[\"\u201d]", re.IGNORECASE)      # "my notes.md"
# In the clause of the deed, before it: it is no deed yet, or someone else's words.
_NOT_YET_RE = re.compile(r"\b(?:if|once|until|when|whether|unless|not|nothing|never|no|say|says|said|as though|would)\b",
                         re.IGNORECASE)
# Anywhere in its sentence: what it says went is on a card, for the owner's click.
_ON_A_CARD_RE = re.compile(r"\b(?:cards?(?!\s+(?:numbers?|details)\b)|approvals?|approve|your\s+ok|your\s+click|waiting|waits)\b", re.IGNORECASE)
# The report gives the owner a plain reason why there was nothing to change or put on a card.
_NOTHING_TO_DO_RE = re.compile(r"\bthere(?:['\u2019]s|\s+(?:were|was|are|is)(?:n'?t|n\u2019t)?)\s+(?:no|none|nothing|any)\b(?!\s+(?:need|else|you)\b)|\bthere\s+(?:were|was|are|is)n[\u2019']t\b"
                               r"|\bnothing\s+(?:to|needed|needs)\b|\bnone\s+(?:of|were|was|are|is)\b|\balready\s+(?:on|in|there|done|set)\b|\byou(?:['\u2019]ve|\s+have)?\s+already\s+(?:applied|submitted|sent)\b",
                               re.IGNORECASE)
_QUOTED_RE = re.compile(r"\"[^\"\n]{0,400}\"|\u201c[^\u201d\n]{0,400}\u201d")


def _claims(pattern: re.Pattern[str], sentence: str) -> bool:
    found = pattern.search(sentence)
    if found is None or _ON_A_CARD_RE.search(sentence):
        return False
    return not _NOT_YET_RE.search(sentence[:found.start()].rsplit(",")[-1] + sentence[found.start():found.end()])


def _own(goal: str) -> str:
    """The request without the words that only lead in to it ("Quick task: save ..." is "save ..."): everything here reads
    it so, and one without such words is left as it is."""
    return _led(goal)[0]


def _led(goal: str) -> tuple[str, str]:
    """(_own(goal), the words left out of it)."""
    text = _HELLO_RE.sub("", (goal or "").strip(), count=1)
    out = ""
    for _ in range(LEAD_INS):
        ends = _PASTE_RE.search(text)
        if ends and ends[0] == ":" and _GOES_TO_RE.search(text[max(0, ends.start() - LEAD_IN_CAP):ends.start()]) and _NAME_ENDS_RE.match(text, ends.end()):
            text = text[:ends.start()] + text[ends.end():]
            continue
        dash = _DASH_RE.search(text, 0, ends.start() if ends else len(text))
        for found in (dash, ends):
            if found is None or found[0] not in (":", *_DASHES):
                continue
            start = max((mark.end() for mark in _ENDS_RE.finditer(text, 0, found.start())), default=0)
            words = text[start:found.start()].strip(" ,")
            if not words or len(words) > LEAD_IN_CAP or not _LEADS_IN_RE.search(_LEAD_RE.sub("", words + " ").strip() or "jarvis"):
                continue
            after = text[found.end():].lstrip()
            earlier = text[:start]
            if _BRINGS_RE.search(earlier) or _HERE_IT_IS_RE.search(earlier) or _A_TEXT_RE.search(earlier) or _SIGNED_RE.search(after[-120:]):
                continue
            if re.search(rf"(?:{_WANTS})\s*$", words, re.IGNORECASE) and _WANTED_THING_RE.match(after):
                after = "I need " + after
            text, out = earlier + after, f"{out} {words}"
            break
        else:
            break
    return text, out


def _spoken(goal: str) -> str:
    """The request without what the owner pasted under it: to its first line break, or a ':' or a greeting that brings a
    text in. What is cut asks for nothing, so a request cut too short only asks for less."""
    text = _own(goal)
    found = _PASTE_RE.search(text)
    return text[:found.start()] if found else text


def _names_after(goal: str) -> tuple[set[str], set[str]]:
    """(the file names in a text the owner brought with the request, which a report may speak of; those that the words
    after a line break or a ':' send the work to, where they may as well be the request going on), folded. "Look up dog
    breeds: save five to breeds.txt" is no sign that such a file is there."""
    text = _own(goal)
    found = _PASTE_RE.search(text)
    if found is None:
        return set(), set()
    before, rest = text[:found.start()], re.sub(r"[^\S\n]+", " ", text[found.start():][:TEXT_READ_CAP])      # (a long run would be slow to split)
    names = {name.casefold() for name in _NAME_RE.findall(rest)}
    if not names or found[0] not in ("\n", ":") or _BRINGS_RE.search(before) or _HERE_IT_IS_RE.search(before):
        return names, set()
    others: list[str] = []
    place = found[0] == ":" and bool(_OUTPUT_RE.search(before[-60:]))
    for sentence in _SENTENCE_RE.split(rest.removeprefix(":")):
        if not sentence.strip():
            continue
        if place and _NAME_NEXT_RE.match(" " + sentence.strip()):        # "Output: breeds.txt"
            place = False
            continue
        place = sentence.endswith(":") and bool(_OUTPUT_RE.search(sentence[-60:-1]))
        for clause in _CLAUSE_RE.split(sentence):
            opens = _LEAD_RE.sub("", _BULLET_RE.sub("", clause.strip()))
            if _SAVES_RE.search(opens) or _MAKES_RE.search(opens) or _SENDS_RE.search(opens):
                break                     # (to the end of its sentence: "save a list of cats, dogs and owls to x.md")
            others.append(clause)
    opening = _LEAD_RE.sub("", (_ENDS_RE.split(before.strip()) or [""])[-1])
    if _A_TEXT_RE.search(before) and not _WORK_RE.search(opening):
        return names, set()
    known = {name.casefold() for name in _NAME_RE.findall("\n".join(others))}
    return known, names - known


def _stem(word: str) -> str:
    word = re.sub(r"['\u2019]s?$", "", word.casefold())
    for ends in ((("ies", "y"), ("es", "e"), ("s", "")), (("ing", ""), ("ed", ""))):      # "meetings", then "meeting"
        for end, put in ends:
            if word.endswith(end) and len(word) - len(end) >= 3 and not word.endswith("ss"):
                word = word[:-len(end)] + put
                break
    return word.rstrip("e")[:STEM_CAP] or word


_GENERIC_STEMS = frozenset(_stem(word) for word in _GENERIC)


def _stems(text: Any) -> set[str]:
    """What ``text`` is about: its words by their stems, but the ones any request holds."""
    if not isinstance(text, str):
        return set()
    found = {_stem(word) for word in _WORD_RE.findall(text[:TEXT_READ_CAP]) if len(word) >= 3}
    return found - _GENERIC_STEMS


def _said(value: Any) -> Iterable[str]:
    """Every text of a call's input."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for inner in value.values():
            yield from _said(inner)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from _said(inner)


def _hosts(text: str) -> set[str]:
    found = set()
    for link in _LINK_RE.findall(text or ""):
        host = link_host(link.rstrip(_LINK_TAIL))
        if host:
            found.add(site_of(host) or host.casefold())
    return found


def _near(words: set[str], others: set[str], least: int = 1) -> bool:
    """``least`` of ``words`` stand in ``others`` too, or as many as there are."""
    return len(words & others) >= min(least, len(words))


def _latin(text: str) -> bool:
    """Its words can be told apart and matched: most of its letters are ASCII."""
    letters = [char for char in text if char.isalpha()]
    return bool(letters) and sum(char.isascii() for char in letters) * 2 > len(letters)


def _named_in(piece: str) -> tuple[bool, set[str]]:
    """(whether ``piece``, opened by a verb that writes, plainly sends its work to a file it names; the files it names in a
    place that may as well be one to read, folded)."""
    unclear: set[str] = set()
    for found in _PLACE_RE.finditer(piece):
        before = piece[:found.start()].rstrip()
        if _ITS_WORDS_RE.search(before):
            break
        way = found[1].casefold()
        if ((way in ("in", "inside") and not _PUTS_IN_RE.search(before)) or _TIED_RE.search(before)
                or (way == "to" and (not _PUTS_TO_RE.search(piece) or _ANY_NAME_RE.search(before)))):
            unclear.add(found[2].casefold())
            continue
        return True, set()
    return False, unclear - _COMMON_FILES


def _made_in(clause: str) -> set[str]:
    """The files a clause names for what it asks to have made, folded; () where it opens with any other word."""
    if not _MAKES_RE.search(clause):
        return set()
    named = set()
    for found in (*_CALLED_RE.finditer(clause), *_NOTES_IN_RE.finditer(clause), *_MAKES_IT_RE.finditer(clause), *_SAVED_TO_RE.finditer(clause)):
        before, way = clause[:found.start(1)], found[1].casefold()
        if (_ITS_WORDS_RE.search(before) or (_HOW_TO_RE.search(before) and not _IN_ONE_RE.search(before)
                                                 and (way not in ("called", "named") or _A_SHEET_RE.search(before))) or (way in ("called", "named") and _THERE_RE.search(before))
                or (way == "into" and _FILLED_RE.search(before))):
            continue
        named.add(found[2].casefold())
    return named - _COMMON_FILES


def _reads(goal: str) -> tuple[list[tuple[frozenset[str], str]], set[str]]:
    """(what asks_of gives, the files the owner named that the records must hold somewhere)."""
    found: list[tuple[frozenset[str], str]] = []
    named: set[str] = set()
    lists = False
    spoken = _QUOTED_RE.sub(" ", _QUOTED_PLACE_RE.sub(r"\1", _spoken(goal)))      # (what they quote asks for nothing)
    for sentence in _SENTENCE_RE.split(" ".join(spoken.split())):                 # (a long run of spaces would be slow to split)
        if _UNSURE_RE.search(_LEAD_RE.sub("", sentence.strip())):
            continue
        says = reminds = False                      # a clause before this one opened a message's own words
        pieces = [piece.strip() for piece in _CLAUSE_RE.split(_THEN_RE.sub(", then ", sentence))]
        clauses = [_LEAD_RE.sub("", piece).strip(" .!?;:") for piece in pieces]
        for place, clause in enumerate(clauses):
            if _CHOICE_RE.search(clause) and not _TELLS_RE.search(clause):
                continue
            if place == 0 and _EMAIL_THEM_RE.search(clause):
                says = bool(_SAYS_RE.search(clause))
                found.append((_MAIL | {_SENT, "file"}, M_MAIL))
                continue
            asked = [(kinds, words) for pattern, kinds, words in _ASKS if pattern.search(clause)][:1]
            if says and pieces[place][:5].casefold() != "then " and not (reminds and _A_NEW_RE.search(clause)):
                found += [ask for ask in asked if ask[1] not in (M_FILE, M_SENT)]
                continue
            says, reminds = bool(_SAYS_RE.search(clause)), bool(_REMINDS_RE.search(clause))
            if not asked and _SAVES_RE.search(clause):
                piece = clause            # "a list of pros and cons to x.md": to where the next request opens
                for later in range(place + 1, len(clauses)):
                    more = clauses[later]
                    if len(piece) > SENTENCE_CAP or _SAVES_RE.search(more) or _VERB_RE.search(more) or _CHOICE_RE.search(more):
                        break
                    piece += " , " + more
                plain, unclear = _named_in(piece[:2 * SENTENCE_CAP])
                named |= unclear
                asked = [(frozenset({"file", _FILES}), M_FILE)] if plain else []
                lists |= plain and bool(_LISTS_RE.search(clause))
            if not asked:
                named |= _made_in(clause[:SENTENCE_CAP])
            found += [ask for ask in asked if ask[1] != M_SENT or not _NOT_SENT_RE.search(goal)]
    if lists and any(words == M_FILES for _kinds, words in found):       # "Move them and save a list to moved.md": two things
        found = [(kinds - {_FILES}, words) if words == M_FILE else (kinds, words) for kinds, words in found]
    return found, named


def asks_of(goal: str) -> list[tuple[frozenset[str], str]]:
    """What the request plainly asks to be made or changed: (the records any one of which shows it, its words)."""
    return _reads(goal)[0]


def _pc_asks(goal: str) -> set[str]:
    """The PC controls the request asks for at once, as agent.owner reads the owner's words before it lets one through."""
    from . import owner                   # (it brings the desktop's modules: only when a task ends)

    own = _own(goal)
    goal = goal if own == goal.strip() else own       # (a line break before it all is a sign of a paste to agent.owner)
    asks, _opens = owner._wanted([(goal, False)])
    short = len(goal.split()) <= PC_WORDS             # ("Resume and cover letter for ...": no word to a player)
    return {asked.kind for _key, asked in asks if short or asked.kind != "media"}


def _sites_asked(goal: str) -> set[str]:
    """The sites whose addresses the owner typed, but in a sentence that may leave them out."""
    found: set[str] = set()
    text = _own(goal)
    spoken = _spoken(goal)
    paste = _PASTE_RE.search(text)
    links = _FIRST_LINKS_RE.match(text[paste.end():]) if paste else None
    if links and _READS_RE.search(spoken) and not _UNSURE_RE.search(spoken):
        found |= _hosts(links[1])
    for sentence in re.split(r"(?<=[.!?;])\s+", spoken):
        if _READS_RE.search(sentence) and not _UNSURE_RE.search(sentence):
            for address in owner_addresses(sentence):
                found |= _hosts(address)
    return found


def _from_itself(goal: str) -> bool:
    return bool(_FROM_ITSELF_RE.search(_LEAD_RE.sub("", _own(goal)))) and not _THEIRS_RE.search(_own(goal))


def _brings_its_text(goal: str) -> bool:
    """"Summarise this email: ...": what the request is about came with it."""
    text = _own(goal)
    found = _PASTE_RE.search(text)
    if found is None or not _POINTS_AT_RE.search(_LEAD_RE.sub("", text[:found.end()])):
        return False
    return len(_LINK_RE.sub(" ", text[found.end():]).split()) >= PASTE_WORDS


class Proof:
    """See the module docs. Thread-safe: tool calls may come side by side. Its repr holds counts only."""

    def __init__(self, goal: str) -> None:
        self._lock = threading.Lock()
        self._goal = goal or ""
        self._more: list[str] = []        # what the owner typed after it
        self._made: set[str] = set()      # what was made or changed: a card's kind, or _PC, _OPENED, _FILES, _SENT
        self._pc: set[str] = set()        # the PC controls that were carried out
        self._read: set[str] = set()      # the stems of what was read, looked for or put on a card
        self._written: dict[str, set[str]] = {}    # a file's folded name -> the stems of its name and text
        self._empty: set[str] = set()     # files with nothing in them
        self._reached: set[str] = set()   # the sites whose pages were read or opened
        self._seen: set[str] = set()      # every site named in what was read
        self._names: set[str] = set()     # every file name in what was read
        self._opened_files: set[str] = set()       # ... of the files that were read themselves
        self._card_names: set[str] = set()         # the new names a file card would give
        self._places: set[str] = set()    # the tools that found it something
        self._worked = 0
        self._asks: list[tuple[frozenset[str], str]] = []      # _reads(goal), for the question at hand
        self._asked_files: set[str] = set()

    def __repr__(self) -> str:
        return f"Proof({self._worked} call(s), {len(self._written)} file(s), {len(self._made)} kind(s) made)"

    # ---- the records ------------------------------------------------------------------------------------

    def owner_said(self, words: str) -> None:
        with self._lock:
            self._more.append(words or "")

    def files_changed(self, count: int) -> None:
        with self._lock:
            if count > 0:
                self._worked += 1
                self._made.add(_FILES)

    def sent(self) -> None:
        with self._lock:
            self._worked += 1
            self._made.add(_SENT)

    def ran(self, tool: Tool | None, args: Any, result: ToolResult, *, asked: bool = False) -> None:
        if tool is None or asked or result.is_error or tool.tier in (TIER_SHOW, TIER_WAIT, TIER_END):
            return
        args = args if isinstance(args, Mapping) else {}
        name = tool.name
        if name == "write_file":
            self._wrote(args, result)
            return
        if name == "propose_files" and result.code == "waiting" and isinstance(args.get("steps"), (list, tuple)):
            with self._lock:
                self._card_names |= {step["name"] for step in args["steps"]
                                     if isinstance(step, Mapping) and isinstance(step.get("name"), str)}
        if result.code and not (name in ("propose_action", "open_thing") and result.code == "waiting"):
            return                        # held, or it waits for a click: files_changed and sent tell of those
        if WALL_NOTE in result.text:
            return                        # a captcha or a consent wall is no page that was reached
        body = untrusted_text(result.text).replace(SECRET_MARK, " ")      # (Jarvis's own words, not the page's)
        said = " ".join(_said({key: value for key, value in args.items() if key != "line"}))
        read, seen = _stems(body) | _stems(said), _hosts(body[:TEXT_READ_CAP])
        names = {found.casefold() for found in _ANY_NAME_RE.findall(body[:TEXT_READ_CAP])}
        with self._lock:
            self._worked += 1
            if name == "pc_control":
                self._made.add(_PC)
                self._pc.add(str(args.get("kind", "")))
                return
            self._read |= read
            self._seen |= seen
            self._names |= names
            self._places.add(name)
            if name == "propose_action":
                self._made |= set(result.made)
                self._seen |= _hosts(said)
                self._reached |= _hosts(said)     # a card that opens or links that page is what was asked for
            elif name in ("read_file", "file_read"):
                self._opened_files |= {value.casefold() for label, value in result.fields if label == "File"}
                self._opened_files |= {found.casefold() for found in _ANY_NAME_RE.findall(said)}
                self._names |= self._opened_files
            elif name == "open_thing":
                self._names |= {found.casefold() for found in _ANY_NAME_RE.findall(said)}
                self._made.add(_OPENED)
                self._reached |= _hosts(said)
            elif name in ("open_page", "fetch_text", "click"):
                self._reached |= _hosts(said) | _address(body)

    def _wrote(self, args: Mapping[str, Any], result: ToolResult) -> None:
        name = next((value for label, value in result.fields if label == "File"), str(args.get("name", ""))).casefold()
        text = args.get("text")
        stems = _stems(name) | _stems(text)
        with self._lock:
            self._worked += 1
            self._written[name] = stems
            self._empty.discard(name)
            if not (isinstance(text, str) and text.strip()):
                self._empty.add(name)

    # ---- the question ------------------------------------------------------------------------------------

    def missing(self, summary: str, outputs: Sequence[str], folder: Any) -> tuple[str, ...]:
        """See the module docs. The same words once each, MISSING_MAX at most."""
        with self._lock:
            self._asks, self._asked_files = _reads(self._goal)
            files = {name for name in self._written if folder is not None and folder.exists(name)}
            full = files - self._empty
            found: list[str] = []
            if not self._worked:
                return () if self._needs_none() and not self._claimed(summary, set(), set()) else (M_NOTHING,)
            if any(str(name).replace("\\", "/").casefold() in self._empty for name in outputs):
                found.append(M_EMPTY_FILE)
            made = self._made | ({"file"} if full else set())
            lead = _led(self._goal)[1]
            as_a_to_do = bool(_A_TASK_RE.search(lead)) and bool(self._made & _TODO)
            if not self._more and not as_a_to_do:            # (what they typed since may have taken any of it back)
                told = bool(_NOTHING_TO_DO_RE.search((summary or "")[:TEXT_READ_CAP]))
                found += [words for kinds, words in self._asks if not kinds & made and (words == M_FILE or not told)]
                known = files | self._names
                theirs = {name.casefold() for name in _ANY_NAME_RE.findall(self._goal)}
                like = [_name_words(name) for name in self._opened_files - theirs]      # ("budget.md": Budget 2026.txt was read)
                like += [_name_words(name if "." in name else name + ".") for name in self._card_names if _FILES in made]
                if not told and any(not _known(name, known) and not any(_name_words(name) <= words for words in like)
                                    for name in self._asked_files):
                    found.append(M_ASKED_FILE)
                if _pc_asks(self._goal) - self._pc:
                    found.append(M_PC)
                if _sites_asked(self._goal) - self._reached:
                    found.append(M_SITE)
            found += self._claimed(summary, made, files)
            found += self._about(outputs, full)
            return tuple(dict.fromkeys(found))[:MISSING_MAX]

    def _needs_none(self) -> bool:
        """A poem, an explanation, a text they gave to sum up: the answer is the whole work, and nothing else was asked
        for."""
        return ((_from_itself(self._goal) or _brings_its_text(self._goal)) and not self._asks and not self._asked_files
                and not _sites_asked(self._goal))

    def _claimed(self, summary: str, made: set[str], files: set[str]) -> list[str]:
        found = []
        # (a name in the request itself is no record: "save it to breeds.txt", "The list is in breeds.txt"; in a text they
        # pasted it is)
        theirs, wanted = _names_after(self._goal)
        known = files | self._names | theirs
        text = _QUOTED_RE.sub(" ", _QUOTED_NAME_RE.sub(r"\1", (summary or "")[:TEXT_READ_CAP]))
        own = _LEAD_RE.sub("", _own(self._goal))
        how = bool(_ASKS_HOW_RE.search(_WHEN_YOU_RE.sub("", own)))      # "It is saved in settings.json" answers it
        finds = bool(wanted) and bool(_FINDS_RE.search(_spoken(own))) and not self._goal.rstrip().endswith("?")      # "Find out which are popular: save five to x.txt"
        a_reply = bool(made & _MAIL) or any(words == M_MAIL for _kinds, words in self._asks)
        for place, sentence in enumerate(_SENTENCE_RE.split(text.strip())):
            sentence = sentence[:SENTENCE_CAP]
            found += [words for pattern, kinds, words in (_CLAIMS if place else _FIRST_CLAIMS) if not kinds & made and _claims(pattern, sentence)]
            if a_reply and _SENT not in made and _claims(_REPLY_SENT_RE, sentence):
                found.append(M_SENT)
            if _FILES not in made and _claims(_WROTE_RE, sentence):      # (a file card's new names are its own)
                said = _LINK_RE.sub(" ", sentence)
                deed = _WROTE_RE.search(said)
                there = _SAVED_THERE_RE if deed and deed[0].casefold().endswith("saved") else _PUT_THERE_RE
                found += [M_NAMED_FILE for name in _NAME_RE.finditer(said) if not _known(name[0], known) and not (
                    name[0].casefold() in wanted and deed and not (
                        name.start() >= deed.end() and there.search(said[deed.end():name.start()])))]
            elif (not how or finds) and _FILES not in made:
                lies = _LIES_RE.search(sentence) if _claims(_LIES_RE, sentence) else None
                if lies and not _NOT_YET_RE.search(sentence[:lies.start()]) and not _ADVICE_RE.search(
                        sentence[:lies.start()]) and not (
                        lies[1].casefold() in _COMMON_FILES or _known(lies[1], known)) and (
                        not how or lies[1].casefold() in wanted) and not (
                        lies[1].casefold() in wanted and _LATER_RE.search(sentence[lies.end():])):
                    found.append(M_NAMED_FILE)
        named = _hosts(text)
        if named and not named & (self._seen | self._reached | _hosts(self._words())):
            found.append(M_SOURCE)
        return found

    def _about(self, outputs: Sequence[str], full: set[str]) -> list[str]:
        """What was read or written holds some of the request's own words. What the owner's own words let through (the PC,
        an open, their files, a Send) and their own mail, calendar, notes and files are about it already ("Catch me up")."""
        words = self._words()
        asked = _stems(words) if _latin(words) else set()
        if not asked or _from_itself(self._goal) or _brings_its_text(self._goal):
            return []
        if outputs or any("file" in kinds for kinds, needed in self._asks if needed == M_FILE):
            held = set().union(*(self._written[name] for name in full)) if full else set()
            if not full or _near(asked, held) or (self._read and _near(held, self._read, 3)):
                return []
            return [M_ABOUT]
        if self._made:
            return []
        if self._places & _PRIVATE:
            return []
        return [] if _near(asked, self._read.union(*self._written.values())) else [M_ABOUT]

    def _words(self) -> str:
        return " ".join([self._goal, *self._more])


def _known(name: str, known: Iterable[str]) -> bool:
    return any(whole.endswith(name.casefold()) for whole in known)


def _name_words(name: str) -> set[str]:
    return {_stem(word) for word in _WORD_RE.findall(name.rpartition(".")[0].replace("_", " "))} or {name}


def _address(body: str) -> set[str]:
    """The site of the page a call ended on (tools._opened_text's "Address:" row)."""
    match = re.search(r"^Address: (\S+)", body, re.MULTILINE)
    return _hosts(match[1]) if match else set()


def what_is_missing(missing: Sequence[str]) -> str:
    """"a", "a or b", "a, b or c"."""
    return " or ".join([", ".join(missing[:-1]), missing[-1]]) if len(missing) > 1 else "".join(missing)


__all__ = ["MARKED_PARTIAL", "Proof", "SENT_BACK", "asks_of", "what_is_missing"]
