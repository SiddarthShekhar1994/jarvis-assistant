"""A safe reader for PowerShell commands (PLAN-full-access section 3a): the command is PARSED by PowerShell's own parser and
described as a tree. It is never run, expanded or invoked. This half only reads; deciding (the limits, the policy) is a
later part. The base of a security check, so one rule above all: what the reader cannot describe shows as ``Other``
(kind "other" for a node type it knows by name, "unknown" for one it has never heard of, or one nested too deep). Nothing
is dropped, and a policy must treat both kinds as "can't be read".

    PowerShellParser().parse(command) -> Parsed      the real one: powershell.exe (Windows PowerShell 5.1) by full path
    load(json_text) -> Parsed                        the helper script's JSON, strictly: a shape it doesn't know is ParseProblem
    check_command(command) -> bytes                  the refusals made before anything starts (what the script is given)
    walk(node) -> every node below and including it, in order

The tree (assets/pc_parse.ps1 writes it, ``load`` reads it; every node is a frozen dataclass whose repr shows no text):

    Parsed          incomplete, errors (the parse error ids), tokens (TokenFacts), script (a ScriptBlock)
    TokenFacts      count, stop_parsing (``--%``), here_strings, backtick_newlines (backtick line breaks), comments
    ScriptBlock     blocks (Block: name begin/process/end/dynamicparam, unnamed, statements), extras (param block,
                    attributes, using statements: always Other), requires (a #requires line)
    statements      Pipeline (elements: Command / ExprElement) - everything else (if, foreach, function, assignment, try,
                    using, class, data, trap, ...) is Other with its AST type name
    Command         invocation (none / & / .), name_text, name_constant, name (a node), elements (Parameter or an argument,
                    in order), redirections, stop_parsing, defining_keyword
    Parameter       name as typed (no dash), dash (the character typed: "-", an en dash, ...), argument (the attached
                    ``-Name:value``) or None
    arguments       Str (a constant string) / Num (a number) / Expandable (parts) / Variable / Splat / ArrayLit (a, b) /
                    ArrayExpr @(...) / SubExpr $(...) / Paren (...) / ScriptBlock {...} / Hashtable / Member / MethodCall /
                    TypeLiteral / Convert ([int]x) / Index / Unary / Binary (the operator's name) / Other
    Redirection     form file / merge, stream, to_stream, append, operator, target

Only a Str and a Num are constants (``is_constant``); their ``value`` is the true value. PowerShell treats an en dash, an
em dash, a horizontal bar and the curly quotes as real dashes and quotes: ``Parameter.dash`` and ``Str.value`` show what it
read. A command with a parse error comes back too (``Parsed.ok`` is False): the caller refuses it.

ParseProblem(reason) is raised for every failure, never a half-result. The reason is one of ``REASONS``: not_text,
too_long, nul, bad_text, control, hidden, loads_code (refused before anything starts), no_powershell, script_missing,
script_changed, start_failed, timeout, exit_code, too_much_output, bad_output, script_failed (the helper), bad_json,
bad_shape, too_deep (the answer). The text of the command is never in the message.

Testing: while the test guard is on (desktop.backend.TEST_GUARD_ENV) constructing the real ``PowerShellParser`` raises
RealBackendInTests, and so does starting powershell.exe with ``run_process``. Tests give ``PowerShellParser`` a ``runner``
(a fake process) or serve recorded JSON to ``load``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, ClassVar

from ..desktop.backend import RealBackendInTests, real_backend_blocked
from ..desktop.guard import hidden_char

ASSETS = Path(__file__).resolve().parent / "assets"
SCRIPT = ASSETS / "pc_parse.ps1"
# The helper script's sha256, checked before every start. A change to pc_parse.ps1 is a change to this line.
SCRIPT_SHA256 = "98560d7261923e9a1646bf72141c0829787903c1b3db526aba01d456770ac20a"

JSON_VERSION = 1
MAX_COMMAND_CHARS = 4_000
TIMEOUT_S = 10.0
MAX_OUTPUT_BYTES = 2_000_000
MAX_DEPTH = 64                                   # nodes below one another (the script itself stops at 48)
CREATE_NO_WINDOW = 0x08000000
EXECUTION_POLICY = "RemoteSigned"                # -File needs a policy that runs a local script (Restricted refuses it)
_REAL_SHELLS = frozenset({"powershell.exe", "pwsh.exe", "powershell", "pwsh"})

REASONS = ("not_text", "too_long", "nul", "bad_text", "control", "hidden", "loads_code", "no_powershell", "script_missing",
           "script_changed", "start_failed", "timeout", "exit_code", "too_much_output", "bad_output", "script_failed",
           "bad_json", "bad_shape", "too_deep")


# PowerShell acts on these while it only parses: ``using module`` reads the module (a network share too) and a DSC
# ``configuration`` block loads resource modules. No PC job needs either, so the parser never sees them.
_USING_RE = re.compile(r"\busing\b", re.IGNORECASE)
_USING_WHAT_RE = re.compile(r"module|assembly", re.IGNORECASE)
_CONFIGURATION_RE = re.compile(r"\bconfiguration\b", re.IGNORECASE)
_DSC_RE = re.compile(r"import-dscresource", re.IGNORECASE)


def loads_code(command: str) -> bool:
    """True when parsing ``command`` could make PowerShell load something (on purpose it also catches a few harmless ones)."""
    return bool((_USING_RE.search(command) and _USING_WHAT_RE.search(command))
                or (_CONFIGURATION_RE.search(command) and "{" in command) or _DSC_RE.search(command))


class ParseProblem(Exception):
    """The command could not be read. ``reason`` is one of REASONS: a fixed word, never any of the command's text."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# --------------------------------------------------------------------------
# The tree
# --------------------------------------------------------------------------

class Node:
    """Base of every node: the repr shows the type only (a node holds the command's text)."""
    kind: ClassVar[str] = ""

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"

    @property
    def is_constant(self) -> bool:
        """A true constant: a string or a number, whose ``value`` is what it is. Nothing else is."""
        return False


@dataclass(frozen=True, repr=False)
class Str(Node):
    kind: ClassVar[str] = "string"
    text: str
    string_type: str          # bareword / single / double / here_single / here_double
    value: str                # the true value: escapes and curly quotes read the way PowerShell reads them

    @property
    def is_constant(self) -> bool:
        return True


@dataclass(frozen=True, repr=False)
class Num(Node):
    kind: ClassVar[str] = "number"
    text: str
    number_type: str          # Int32, Int64, Double, Decimal ...
    value: str                # the value as text, culture-free

    @property
    def is_constant(self) -> bool:
        return True


@dataclass(frozen=True, repr=False)
class Expandable(Node):
    kind: ClassVar[str] = "expandable"
    text: str
    string_type: str
    raw: str                  # the string before expansion ("a $x b")
    parts: tuple[Node, ...]   # the variables and sub-expressions inside it


@dataclass(frozen=True, repr=False)
class Variable(Node):
    kind: ClassVar[str] = "variable"
    text: str
    name: str                 # as typed after the sigil, with its scope or drive ("env:TEMP", "script:x")
    drive: str | None


@dataclass(frozen=True, repr=False)
class Splat(Node):
    kind: ClassVar[str] = "splat"
    text: str
    name: str
    drive: str | None


@dataclass(frozen=True, repr=False)
class ArrayLit(Node):
    kind: ClassVar[str] = "array"
    text: str
    items: tuple[Node, ...]


@dataclass(frozen=True, repr=False)
class ArrayExpr(Node):
    kind: ClassVar[str] = "array_expr"
    text: str
    statements: tuple[Node, ...]


@dataclass(frozen=True, repr=False)
class SubExpr(Node):
    kind: ClassVar[str] = "subexpr"
    text: str
    statements: tuple[Node, ...]


@dataclass(frozen=True, repr=False)
class Paren(Node):
    kind: ClassVar[str] = "paren"
    text: str
    pipeline: Node


@dataclass(frozen=True, repr=False)
class Pair(Node):
    key: Node
    value: Node


@dataclass(frozen=True, repr=False)
class Hashtable(Node):
    kind: ClassVar[str] = "hashtable"
    text: str
    pairs: tuple[Pair, ...]


@dataclass(frozen=True, repr=False)
class Member(Node):
    kind: ClassVar[str] = "member"
    text: str
    target: Node
    member: Node
    static: bool


@dataclass(frozen=True, repr=False)
class MethodCall(Node):
    kind: ClassVar[str] = "method_call"
    text: str
    target: Node
    member: Node
    static: bool
    arguments: tuple[Node, ...]


@dataclass(frozen=True, repr=False)
class TypeLiteral(Node):
    kind: ClassVar[str] = "type_literal"
    text: str
    type: str


@dataclass(frozen=True, repr=False)
class Convert(Node):
    kind: ClassVar[str] = "convert"
    text: str
    type: str
    child: Node


@dataclass(frozen=True, repr=False)
class Index(Node):
    kind: ClassVar[str] = "index"
    text: str
    target: Node
    index: Node


@dataclass(frozen=True, repr=False)
class Unary(Node):
    kind: ClassVar[str] = "unary"
    text: str
    operator: str             # PowerShell's TokenKind name: Not, Minus, Join, Split, PlusPlus ...
    child: Node


@dataclass(frozen=True, repr=False)
class Binary(Node):
    kind: ClassVar[str] = "binary"
    text: str
    operator: str             # Plus, Format, Ieq, Replace, Join, DotDot, And, Is ...
    left: Node
    right: Node


@dataclass(frozen=True, repr=False)
class Other(Node):
    """What the reader does not describe: ``known`` (kind "other") is an AST type it knows by name, else (kind "unknown")
    one it has never heard of or one nested too deep. A policy refuses both."""
    ast: str
    text: str
    known: bool

    @property
    def kind(self) -> str:    # type: ignore[override]
        return "other" if self.known else "unknown"


@dataclass(frozen=True, repr=False)
class Parameter(Node):
    kind: ClassVar[str] = "parameter"
    text: str
    name: str                 # as typed, without the dash and the colon
    dash: str                 # the character typed first: "-", an en dash, an em dash or a horizontal bar
    argument: Node | None     # ``-Name:value``'s value


@dataclass(frozen=True, repr=False)
class Redirection(Node):
    kind: ClassVar[str] = "redirection"
    text: str
    form: str                 # file / merge
    stream: str               # Output, Error, Warning, Verbose, Debug, Information, All
    to_stream: str | None     # a merge's target stream
    append: bool
    operator: str             # >, >>, 2>, 2>&1 ...
    target: Node | None       # a file redirection's target


@dataclass(frozen=True, repr=False)
class Command(Node):
    kind: ClassVar[str] = "command"
    text: str
    invocation: str           # none / & / .
    name_text: str
    name_constant: bool       # the name is a plain string: no variable, no expression
    name: Node
    elements: tuple[Node, ...]   # Parameter and arguments, in order
    redirections: tuple[Node, ...]
    stop_parsing: bool        # a ``--%``: the rest of the line is not read as PowerShell
    defining_keyword: bool

    @property
    def name_value(self) -> str | None:
        """The command's name as PowerShell reads it, when it is a plain string."""
        return self.name.value if self.name_constant and isinstance(self.name, Str) else None


@dataclass(frozen=True, repr=False)
class ExprElement(Node):
    """A pipeline element that is an expression (``(Get-Content x) | ...``, ``"text" | ...``)."""
    kind: ClassVar[str] = "expression"
    text: str
    expression: Node
    redirections: tuple[Node, ...]


@dataclass(frozen=True, repr=False)
class Pipeline(Node):
    kind: ClassVar[str] = "pipeline"
    text: str
    background: bool
    elements: tuple[Node, ...]


@dataclass(frozen=True, repr=False)
class Block(Node):
    name: str                 # begin / process / end / dynamicparam
    unnamed: bool             # True for a plain script's one block
    statements: tuple[Node, ...]


@dataclass(frozen=True, repr=False)
class ScriptBlock(Node):
    kind: ClassVar[str] = "script_block"
    text: str
    blocks: tuple[Block, ...]
    extras: tuple[Node, ...]  # a param block, attributes, using statements: always Other
    requires: bool

    @property
    def statements(self) -> tuple[Node, ...]:
        return tuple(statement for block in self.blocks for statement in block.statements)


@dataclass(frozen=True, repr=False)
class Comment:
    text: str
    block: bool

    def __repr__(self) -> str:
        return "Comment()"


@dataclass(frozen=True, repr=False)
class TokenFacts:
    count: int
    stop_parsing: int         # ``--%`` tokens
    here_strings: int
    backtick_newlines: int    # a backtick at the end of a line (a line continuation)
    comments: tuple[Comment, ...]

    def __repr__(self) -> str:
        return "TokenFacts()"


@dataclass(frozen=True, repr=False)
class Parsed:
    incomplete: bool          # the command ends too soon (an open quote, bracket or here-string)
    errors: tuple[str, ...]   # PowerShell's parse error ids
    tokens: TokenFacts
    script: ScriptBlock

    @property
    def ok(self) -> bool:
        return not self.errors and not self.incomplete

    def commands(self) -> list[Command]:
        """Every command anywhere in the tree (nested script blocks and sub-expressions too)."""
        return [node for node in walk(self.script) if isinstance(node, Command)]

    def __repr__(self) -> str:
        return f"Parsed({len(self.errors)} errors)"


def walk(node: Any) -> Iterator[Node]:
    """``node`` and every node below it, in source order. Parameter arguments, hashtable keys and values, redirection
    targets, a command's name and a script block's extras are all visited: nothing is skipped."""
    if isinstance(node, Node):
        yield node
        for each in fields(node):
            yield from walk(getattr(node, each.name))
    elif isinstance(node, tuple):
        for item in node:
            yield from walk(item)


# --------------------------------------------------------------------------
# The strict loader
# --------------------------------------------------------------------------

_EXPR = frozenset({"string", "number", "expandable", "variable", "splat", "array", "array_expr", "subexpr", "paren",
                   "script_block", "hashtable", "member", "method_call", "type_literal", "convert", "index", "unary",
                   "binary", "other", "unknown"})
_ARG = _EXPR | {"parameter"}
_STATEMENT = frozenset({"pipeline", "other", "unknown"})
_ELEMENT = frozenset({"command", "expression", "other", "unknown"})
_REDIRECTION = frozenset({"redirection", "other", "unknown"})
_STRING_TYPES = ("bareword", "single", "double", "here_single", "here_double")
_STREAMS = ("Output", "Error", "Warning", "Verbose", "Debug", "Information", "All")
_BLOCK_NAMES = ("begin", "process", "end", "dynamicparam")
_ERROR_ID_RE = re.compile(r"[A-Za-z0-9_]{1,100}")
_OPERATOR_RE = re.compile(r"[A-Za-z]{1,40}")

# field kinds: str, bool, "str?", ("enum", values), ("node", kinds), ("node?", kinds), ("nodes", kinds)
_SPEC: dict[str, tuple[type, dict[str, Any]]] = {
    "string": (Str, {"text": "str", "string_type": ("enum", _STRING_TYPES), "value": "str"}),
    "number": (Num, {"text": "str", "number_type": "str", "value": "str"}),
    "expandable": (Expandable, {"text": "str", "string_type": ("enum", _STRING_TYPES), "raw": "str",
                                "parts": ("nodes", _EXPR)}),
    "variable": (Variable, {"text": "str", "name": "str", "drive": "str?"}),
    "splat": (Splat, {"text": "str", "name": "str", "drive": "str?"}),
    "array": (ArrayLit, {"text": "str", "items": ("nodes", _EXPR)}),
    "array_expr": (ArrayExpr, {"text": "str", "statements": ("nodes", _STATEMENT)}),
    "subexpr": (SubExpr, {"text": "str", "statements": ("nodes", _STATEMENT)}),
    "paren": (Paren, {"text": "str", "pipeline": ("node", _STATEMENT)}),
    "hashtable": (Hashtable, {"text": "str", "pairs": "pairs"}),
    "member": (Member, {"text": "str", "target": ("node", _EXPR), "member": ("node", _EXPR), "static": "bool"}),
    "method_call": (MethodCall, {"text": "str", "target": ("node", _EXPR), "member": ("node", _EXPR), "static": "bool",
                                 "arguments": ("nodes", _EXPR)}),
    "type_literal": (TypeLiteral, {"text": "str", "type": "str"}),
    "convert": (Convert, {"text": "str", "type": "str", "child": ("node", _EXPR)}),
    "index": (Index, {"text": "str", "target": ("node", _EXPR), "index": ("node", _EXPR)}),
    "unary": (Unary, {"text": "str", "operator": "op", "child": ("node", _EXPR)}),
    "binary": (Binary, {"text": "str", "operator": "op", "left": ("node", _EXPR), "right": ("node", _EXPR)}),
    "parameter": (Parameter, {"text": "str", "name": "str", "dash": "str", "argument": ("node?", _EXPR)}),
    "redirection": (Redirection, {"text": "str", "form": ("enum", ("file", "merge")), "stream": ("enum", _STREAMS),
                                  "to_stream": ("enum?", _STREAMS), "append": "bool", "operator": "str",
                                  "target": ("node?", _EXPR)}),
    "command": (Command, {"text": "str", "invocation": ("enum", ("none", "&", ".")), "name_text": "str",
                          "name_constant": "bool", "name": ("node", _ARG), "elements": ("nodes", _ARG),
                          "redirections": ("nodes", _REDIRECTION), "stop_parsing": "bool", "defining_keyword": "bool"}),
    "expression": (ExprElement, {"text": "str", "expression": ("node", _EXPR), "redirections": ("nodes", _REDIRECTION)}),
    "pipeline": (Pipeline, {"text": "str", "background": "bool", "elements": ("nodes", _ELEMENT)}),
    "script_block": (ScriptBlock, {"text": "str", "blocks": "blocks", "extras": ("nodes", frozenset({"other", "unknown"})),
                                   "requires": "bool"}),
}


def _bad(reason: str = "bad_shape") -> ParseProblem:
    return ParseProblem(reason)


def _object(value: Any, keys: set[str] | frozenset[str]) -> dict[str, Any]:
    """``value`` is an object with exactly these keys (an unknown or a missing one is a bad shape)."""
    if not isinstance(value, dict) or set(value) != set(keys):
        raise _bad()
    return value


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise _bad()
    return value


def _count(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise _bad()
    return value


def _flag(value: Any) -> bool:
    if type(value) is not bool:
        raise _bad()
    return value


def _array(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise _bad()
    return value


def _field(value: Any, spec: Any, depth: int) -> Any:
    if spec == "str":
        return _text(value)
    if spec == "bool":
        return _flag(value)
    if spec == "str?":
        return None if value is None else _text(value)
    if spec == "op":
        if not isinstance(value, str) or not _OPERATOR_RE.fullmatch(value):
            raise _bad()
        return value
    if spec == "pairs":
        pairs = []
        for item in _array(value):
            item = _object(item, {"key", "value"})
            pairs.append(Pair(key=_node(item["key"], _EXPR, depth), value=_node(item["value"], _STATEMENT, depth)))
        return tuple(pairs)
    if spec == "blocks":
        blocks = []
        for item in _array(value):
            item = _object(item, {"name", "unnamed", "statements"})
            if item["name"] not in _BLOCK_NAMES:
                raise _bad()
            blocks.append(Block(name=item["name"], unnamed=_flag(item["unnamed"]),
                                statements=tuple(_node(each, _STATEMENT, depth) for each in _array(item["statements"]))))
        return tuple(blocks)
    kind, allowed = spec
    if kind == "enum":
        if value not in allowed:
            raise _bad()
        return value
    if kind == "enum?":
        if value is not None and value not in allowed:
            raise _bad()
        return value
    if kind == "node":
        return _node(value, allowed, depth)
    if kind == "node?":
        return None if value is None else _node(value, allowed, depth)
    if kind == "nodes":
        return tuple(_node(each, allowed, depth) for each in _array(value))
    raise AssertionError(kind)


def _node(value: Any, allowed: frozenset[str], depth: int) -> Node:
    depth += 1
    if depth > MAX_DEPTH:
        raise ParseProblem("too_deep")
    if not isinstance(value, dict) or not isinstance(value.get("kind"), str):
        raise _bad()
    kind = value["kind"]
    if kind not in allowed:
        raise _bad()
    if kind in ("other", "unknown"):
        _object(value, {"kind", "ast", "text"})
        ast = _text(value["ast"])
        if not re.fullmatch(r"[A-Za-z0-9_]{1,80}", ast):
            raise _bad()
        return Other(ast=ast, text=_text(value["text"]), known=kind == "other")
    cls, spec = _SPEC[kind]
    _object(value, {"kind", *spec})
    built = {name: _field(value[name], each, depth) for name, each in spec.items()}
    if cls is Command:
        name = built["name"]
        if built["name_constant"] != isinstance(name, Str) or built["name_text"] != getattr(name, "text", None):
            raise _bad()            # "constant" means a plain string, and the name's text is the name's own
    return cls(**built)


def load(json_text: str) -> Parsed:
    """The helper script's JSON as a Parsed, strictly: an unknown field, kind or shape raises ParseProblem."""
    if not isinstance(json_text, str):
        raise _bad("bad_json")
    try:
        data = json.loads(json_text, parse_constant=_no_constant)
    except RecursionError as exc:
        raise ParseProblem("too_deep") from exc
    except ValueError as exc:
        raise ParseProblem("bad_json") from exc
    if not isinstance(data, dict) or data.get("v") != JSON_VERSION or type(data.get("v")) is not int:
        raise _bad()
    if set(data) == {"v", "fatal"}:
        raise ParseProblem("script_failed")
    data = _object(data, {"v", "incomplete", "error_count", "errors", "tokens", "script"})
    errors = _array(data["errors"])
    if not all(isinstance(each, str) and _ERROR_ID_RE.fullmatch(each) for each in errors):
        raise _bad()
    if _count(data["error_count"]) != len(errors):
        raise _bad()
    incomplete = _flag(data["incomplete"])
    if incomplete and not errors:
        raise _bad()
    facts = _object(data["tokens"], {"count", "stop_parsing", "here_strings", "backtick_newlines", "comments"})
    comments = []
    for item in _array(facts["comments"]):
        item = _object(item, {"text", "block"})
        comments.append(Comment(text=_text(item["text"]), block=_flag(item["block"])))
    tokens = TokenFacts(count=_count(facts["count"]), stop_parsing=_count(facts["stop_parsing"]),
                        here_strings=_count(facts["here_strings"]), backtick_newlines=_count(facts["backtick_newlines"]),
                        comments=tuple(comments))
    script = _node(data["script"], frozenset({"script_block"}), 0)
    assert isinstance(script, ScriptBlock)
    return Parsed(incomplete=incomplete, errors=tuple(errors), tokens=tokens, script=script)


def _no_constant(name: str) -> Any:
    raise ValueError(name)


# --------------------------------------------------------------------------
# What is refused before anything starts
# --------------------------------------------------------------------------

def check_command(command: Any) -> bytes:
    """The command's UTF-8 bytes, or ParseProblem before anything starts: not text, longer than 4,000 characters, a NUL,
    a character that can't be encoded, a control character other than tab, CR and LF, or a hidden character (a bidi
    control, a zero-width or tag character, a line or paragraph separator: desktop.guard.hidden_char), or
    something PowerShell would load while parsing (``loads_code``)."""
    if not isinstance(command, str):
        raise ParseProblem("not_text")
    if len(command) > MAX_COMMAND_CHARS:
        raise ParseProblem("too_long")
    if "\x00" in command:
        raise ParseProblem("nul")
    for char in command:
        category = unicodedata.category(char)
        if category == "Cs":
            raise ParseProblem("bad_text")
        if category == "Cc" and char not in "\t\r\n":
            raise ParseProblem("control")
        if hidden_char(char):
            raise ParseProblem("hidden")
    if loads_code(command):
        raise ParseProblem("loads_code")
    try:
        return command.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ParseProblem("bad_text") from exc


# --------------------------------------------------------------------------
# Starting the process
# --------------------------------------------------------------------------

@dataclass
class ProcessResult:
    """What a process did: its exit code (None when it never finished), its output (capped), and why it was stopped."""
    returncode: int | None
    stdout: bytes = b""
    timed_out: bool = False
    too_big: bool = False

    def __repr__(self) -> str:
        return "ProcessResult()"


Runner = Callable[..., ProcessResult]


def run_process(argv: list[str], stdin: bytes, *, env: Mapping[str, str], timeout: float, cap: int,
                cwd: str | None = None) -> ProcessResult:
    """Start ``argv`` (no shell, no window), give it ``stdin``, collect at most ``cap`` bytes of output and stop it at
    ``timeout`` seconds or at the cap. While the test guard is on this refuses to start powershell.exe."""
    if real_backend_blocked() and os.path.basename(argv[0]).lower() in _REAL_SHELLS:
        raise RealBackendInTests("PowerShell is never started while the tests run")
    flags = CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=dict(env), cwd=cwd, creationflags=flags, shell=False)
    except (OSError, ValueError) as exc:
        raise ParseProblem("start_failed") from exc
    out = bytearray()
    big = threading.Event()

    def feed() -> None:
        try:
            assert proc.stdin is not None
            proc.stdin.write(stdin)
            proc.stdin.close()
        except (OSError, ValueError):
            pass

    def pump(stream: Any, sink: bytearray | None) -> None:
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    return
                if sink is not None:
                    sink += chunk
                    if len(sink) > cap:
                        big.set()
                        return
        except (OSError, ValueError):
            return

    threads = [threading.Thread(target=feed, daemon=True), threading.Thread(target=pump, args=(proc.stdout, out), daemon=True),
               threading.Thread(target=pump, args=(proc.stderr, None), daemon=True)]
    for thread in threads:
        thread.start()
    timed_out = False
    deadline = time.monotonic() + timeout
    while proc.poll() is None:
        if big.is_set():
            break
        if time.monotonic() >= deadline:
            timed_out = True
            break
        try:
            proc.wait(0.02)
        except subprocess.TimeoutExpired:
            pass
    if proc.poll() is None:
        proc.kill()
        proc.wait()
    for thread in threads[1:]:
        thread.join(2.0)
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        try:
            if stream is not None:
                stream.close()
        except (OSError, ValueError):
            pass
    too_big = big.is_set() or len(out) > cap
    return ProcessResult(returncode=None if (timed_out or too_big) else proc.returncode, stdout=bytes(out[:cap]),
                         timed_out=timed_out, too_big=too_big)


def _system_root(environ: Mapping[str, str]) -> str:
    return environ.get("SystemRoot") or environ.get("SYSTEMROOT") or environ.get("windir") or r"C:\Windows"


def powershell_exe(environ: Mapping[str, str] | None = None) -> str:
    """Windows PowerShell 5.1 by full path: ``%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe``."""
    root = _system_root(os.environ if environ is None else environ)
    return str(Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def child_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The helper's clean environment: only where Windows is. No PATH, no profile or module paths, no secret."""
    root = _system_root(os.environ if environ is None else environ)
    return {"SystemRoot": root, "windir": root, "SystemDrive": os.path.splitdrive(root)[0] or "C:"}


class PowerShellParser:
    """Parses PowerShell commands with powershell.exe running pc_parse.ps1 (which only parses). The real one raises
    RealBackendInTests while the test guard is on; tests pass a ``runner`` (a fake process) or use ``load``."""

    def __init__(self, *, runner: Runner | None = None, script: Path | str = SCRIPT, sha256: str = SCRIPT_SHA256,
                 exe: str | None = None, environ: Mapping[str, str] | None = None) -> None:
        if runner is None and real_backend_blocked():
            raise RealBackendInTests("the real PowerShell parser is never constructed while the tests run")
        self._runner: Runner = runner or run_process
        self._script = Path(script)
        self._sha256 = sha256
        self._exe = exe if exe is not None else powershell_exe(environ)
        self._env = child_env(environ)

    def __repr__(self) -> str:
        return "PowerShellParser()"

    def parse(self, command: str) -> Parsed:
        """``command`` read, not run. ParseProblem(reason) for every failure."""
        return load(self.raw(command))

    def raw(self, command: str) -> str:
        """The helper script's JSON text for ``command`` (what ``load`` reads; the recorder saves it). ParseProblem(reason)
        for every refusal and failure before it."""
        data = check_command(command)
        self._check_script()
        if not os.path.isfile(self._exe):
            raise ParseProblem("no_powershell")
        argv = [self._exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", EXECUTION_POLICY, "-File",
                str(self._script)]
        stdin = base64.b64encode(data) + b"\n"
        result = self._runner(argv, stdin, env=self._env, timeout=TIMEOUT_S, cap=MAX_OUTPUT_BYTES, cwd=_system_root(self._env))
        if result.timed_out:
            raise ParseProblem("timeout")
        if result.too_big or len(result.stdout) > MAX_OUTPUT_BYTES:
            raise ParseProblem("too_much_output")
        try:
            text = result.stdout.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ParseProblem("bad_output") from exc
        if result.returncode != 0:
            try:
                load(text)
            except ParseProblem as problem:
                if problem.reason == "script_failed":
                    raise
            raise ParseProblem("exit_code")
        return text

    def _check_script(self) -> None:
        try:
            body = self._script.read_bytes()
        except OSError as exc:
            raise ParseProblem("script_missing") from exc
        if hashlib.sha256(body).hexdigest() != self._sha256:
            raise ParseProblem("script_changed")
