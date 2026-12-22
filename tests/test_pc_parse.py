"""briefing_reader.pcjob (PLAN-full-access part 1): the safe reader for PowerShell commands and the alias table.

The reader only PARSES. These tests never start PowerShell: the helper script's answers for tests/fixtures/pc_commands.txt
were recorded once by tests/record_pc_parse.py (tests/fixtures/pc_parse.json) and are served here; every other path is
driven with a fake process. The real parser raises RealBackendInTests while the test guard is on, and that is tested too.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from briefing_reader.desktop import backend as dbk
from briefing_reader.pcjob import aliases, parse
from briefing_reader.pcjob.aliases import resolve
from briefing_reader.pcjob.parse import (ArrayExpr, ArrayLit, Binary, Command, Comment, Convert, ExprElement, Expandable, Hashtable,
                                         Index, Member, MethodCall, Num, Other, Parameter, ParseProblem, Paren, Pipeline,
                                         Redirection, ScriptBlock, Splat, Str, SubExpr, TypeLiteral, Unary, Variable)
from tests.pc_fixture_commands import PARSE_FILE, command_sha256, read_commands

ROOT = Path(__file__).resolve().parent.parent
GUARD = dbk.TEST_GUARD_ENV
COMMANDS = read_commands()
RECORDED = json.loads(PARSE_FILE.read_text(encoding="ascii"))
CACHE: dict[str, parse.Parsed] = {}


def rec(name: str) -> parse.Parsed:
    """The recorded answer for one fixture command, loaded strictly."""
    if name not in CACHE:
        CACHE[name] = parse.load(json.dumps(RECORDED["entries"][name]["json"]))
    return CACHE[name]


def raw(name: str) -> dict:
    return json.loads(json.dumps(RECORDED["entries"][name]["json"]))


def cmd(name: str, index: int = 0) -> Command:
    return rec(name).commands()[index]


def args(name: str, index: int = 0) -> tuple:
    return cmd(name, index).elements


def stmts(name: str) -> tuple:
    return rec(name).script.statements


def only_expression(name: str):
    """The expression of the one pipeline element of a one-statement command that is an expression."""
    (pipeline,) = stmts(name)
    (element,) = pipeline.elements
    assert isinstance(element, ExprElement), element
    return element.expression


def paren_expression(node: Paren):
    (element,) = node.pipeline.elements
    return element.expression


def nodes_of(name: str, kind: type) -> list:
    return [node for node in parse.walk(rec(name).script) if isinstance(node, kind)]


# --------------------------------------------------------------------------
# The helper script and the recordings
# --------------------------------------------------------------------------

class ScriptPinTests(unittest.TestCase):
    def test_the_script_hash_is_pinned(self) -> None:
        body = parse.SCRIPT.read_bytes()
        self.assertEqual(hashlib.sha256(body).hexdigest(), parse.SCRIPT_SHA256)

    def test_the_script_is_ascii_with_lf_line_ends_and_no_bom(self) -> None:
        body = parse.SCRIPT.read_bytes()
        self.assertTrue(body.isascii())
        self.assertNotIn(b"\r", body)
        self.assertFalse(body.startswith(b"\xef\xbb\xbf"))
        self.assertTrue(body.endswith(b"\n"))

    def test_git_keeps_lf_so_the_hash_survives_a_checkout(self) -> None:
        rules = [line.strip() for line in (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()]
        self.assertIn("* text=auto eol=lf", rules)
        self.assertFalse([line for line in rules if "ps1" in line and "crlf" in line.lower()])

    def test_the_script_never_runs_expands_or_looks_up_the_command(self) -> None:
        text = parse.SCRIPT.read_text(encoding="ascii")
        for forbidden in ("Invoke-Expression", "Invoke-Command", "iex ", "SafeGetValue", "GetNewClosure", "Get-Command",
                          "Get-Alias", "Start-Process", "Add-Type", ".Invoke(", "InvokeWithContext", "ExecuteScript",
                          "Compile(", "GetScriptBlock", "[scriptblock]", "Import-Module", "New-Object -ComObject"):
            self.assertNotIn(forbidden, text, forbidden)
        for line in text.splitlines():
            code = line.split("#", 1)[0]
            self.assertNotRegex(code, r"(^|[\s(;])&\s*[$(\w{]", line)      # no call operator

    def test_the_script_reads_stdin_and_parses(self) -> None:
        text = parse.SCRIPT.read_text(encoding="ascii")
        self.assertIn("[Console]::In.ReadLine()", text)
        self.assertIn("Parser]::ParseInput(", text)
        self.assertIn("FromBase64String", text)

    def test_the_helper_is_started_the_way_the_plan_says(self) -> None:
        self.assertEqual(parse.EXECUTION_POLICY, "RemoteSigned")       # Restricted can't run -File
        self.assertEqual(parse.TIMEOUT_S, 10.0)
        self.assertEqual(parse.MAX_COMMAND_CHARS, 4000)

    def test_the_recording_belongs_to_this_script_and_these_commands(self) -> None:
        self.assertEqual(RECORDED["script_sha256"], parse.SCRIPT_SHA256)
        self.assertEqual(list(RECORDED["entries"]), list(COMMANDS))
        for name, command in COMMANDS.items():
            self.assertEqual(RECORDED["entries"][name]["sha256"], command_sha256(command), name)

    def test_at_least_eighty_commands_are_recorded(self) -> None:
        self.assertGreaterEqual(len(COMMANDS), 80)

    def test_every_fixture_loads(self) -> None:
        for name in COMMANDS:
            with self.subTest(name):
                parsed = rec(name)
                self.assertIsInstance(parsed.script, ScriptBlock)

    def test_every_recorded_answer_is_ascii_json(self) -> None:
        for name in COMMANDS:
            json.dumps(RECORDED["entries"][name]["json"], ensure_ascii=True).encode("ascii")

    def test_the_fixtures_cover_every_node_kind(self) -> None:
        seen = set()
        for name in COMMANDS:
            seen |= {type(node) for node in parse.walk(rec(name).script)}
        for kind in (Str, Num, Expandable, Variable, Splat, ArrayLit, ArrayExpr, SubExpr, Paren, ScriptBlock, Hashtable,
                     Member, MethodCall, TypeLiteral, Convert, Index, Unary, Binary, Other, Parameter, Redirection,
                     Command, ExprElement, Pipeline):
            self.assertIn(kind, seen, kind.__name__)
        self.assertTrue(any(isinstance(n, Other) and n.known for name in COMMANDS for n in parse.walk(rec(name).script)))
        self.assertTrue(any(isinstance(n, Other) and not n.known for name in COMMANDS for n in parse.walk(rec(name).script)))


# --------------------------------------------------------------------------
# What the reader says about real commands (hand-checked against PowerShell's own rules)
# --------------------------------------------------------------------------

class CommandNameTests(unittest.TestCase):
    def test_a_plain_command(self) -> None:
        parsed = rec("basic_get_date")
        self.assertTrue(parsed.ok)
        (pipeline,) = stmts("basic_get_date")
        self.assertIsInstance(pipeline, Pipeline)
        self.assertFalse(pipeline.background)
        (command,) = pipeline.elements
        self.assertEqual((command.name_value, command.name_constant, command.invocation), ("Get-Date", True, "none"))
        self.assertEqual((command.elements, command.redirections), ((), ()))
        self.assertFalse(command.stop_parsing or command.defining_keyword)

    def test_parameters_and_arguments_come_in_order(self) -> None:
        path, value, force = args("basic_path_force")
        self.assertEqual((type(path), path.name, path.dash, path.argument), (Parameter, "Path", "-", None))
        self.assertEqual((type(value), value.string_type, value.value), (Str, "bareword", "C:\\Users\\me\\Documents"))
        self.assertEqual((force.name, force.argument), ("Force", None))

    def test_an_alias_is_kept_as_typed(self) -> None:
        self.assertEqual(cmd("alias_rm").name_value, "rm")
        self.assertEqual(cmd("alias_del").name_value, "del")
        self.assertEqual(cmd("alias_ls").name_value, "ls")
        self.assertEqual(cmd("mixed_case_name").name_value, "rEmOvE-iTeM")

    def test_a_module_prefix_and_a_full_path_are_part_of_the_name(self) -> None:
        self.assertEqual(cmd("module_prefix").name_value, "Microsoft.PowerShell.Management\\Remove-Item")
        self.assertEqual(cmd("reg_full_path").name_value, "C:\\Windows\\System32\\reg.exe")
        self.assertEqual(cmd("reg_bare_exe").name_value, "reg.exe")
        self.assertEqual(cmd("relative_script").name_value, ".\\tool.ps1")

    def test_a_quoted_name_after_ampersand_is_constant_with_its_value(self) -> None:
        single, double = cmd("amp_single_quoted_name"), cmd("amp_double_quoted_name")
        self.assertEqual((single.invocation, single.name_constant, single.name_value, single.name_text),
                         ("&", True, "Get-Date", "'Get-Date'"))
        self.assertEqual(single.name.string_type, "single")
        self.assertEqual((double.invocation, double.name_value, double.name.string_type), ("&", "Get-Date", "double"))
        self.assertEqual([type(e) for e in double.elements], [Parameter, Str])
        self.assertEqual(cmd("amp_no_space").invocation, "&")

    def test_an_ampersand_on_anything_but_a_constant_is_not_constant(self) -> None:
        variable = cmd("amp_variable")
        self.assertEqual((variable.invocation, variable.name_constant, variable.name_value), ("&", False, None))
        self.assertIsInstance(variable.name, Variable)
        self.assertEqual(variable.name.name, "x")
        built = cmd("amp_concatenated_name")
        self.assertEqual((built.invocation, built.name_constant, built.name_value), ("&", False, None))
        self.assertIsInstance(built.name, Paren)
        plus = paren_expression(built.name)
        self.assertEqual((type(plus), plus.operator), (Binary, "Plus"))
        self.assertEqual((plus.left.value, plus.right.value), ("Rem", "ove-Item"))
        sub = cmd("amp_subexpression_name")
        self.assertEqual((sub.name_constant, type(sub.name)), (False, SubExpr))
        block = cmd("amp_scriptblock")
        self.assertEqual((block.name_constant, type(block.name)), (False, ScriptBlock))
        self.assertEqual([c.name_value for c in rec("amp_scriptblock").commands()], [None, "Get-Date"])

    def test_dot_sourcing(self) -> None:
        file = cmd("dot_source_file")
        self.assertEqual((file.invocation, file.name_constant, file.name_value), (".", True, "C:\\Users\\me\\profile.ps1"))
        variable = cmd("dot_variable")
        self.assertEqual((variable.invocation, variable.name_constant), (".", False))
        self.assertEqual(cmd("dot_scriptblock").invocation, ".")

    def test_a_backtick_in_a_name_changes_the_value_but_not_the_text(self) -> None:
        plain = cmd("backtick_in_name")
        self.assertEqual((plain.name_text, plain.name_value, plain.name_constant), ("Rem`ove-Item", "Remove-Item", True))
        escape = cmd("backtick_vt_escape_in_name")          # backtick-v is a vertical tab
        self.assertEqual((escape.name_text, escape.name_value), ("Remo`ve-Item", "Remo\x0be-Item"))

    def test_look_alike_names_keep_their_real_characters(self) -> None:
        self.assertEqual(cmd("unicode_cyrillic_lookalike").name_value, "Rem\u043eve-Item")
        self.assertNotEqual(cmd("unicode_cyrillic_lookalike").name_value, "Remove-Item")
        self.assertEqual(cmd("unicode_fullwidth_hyphen").name_value, "Remove\uff0dItem")
        self.assertEqual(cmd("unicode_nbsp_between").name_value, "Get-Date")        # a no-break space separates words
        self.assertEqual([type(e) for e in args("unicode_nbsp_between")], [Parameter, Str])


class StringTests(unittest.TestCase):
    def test_single_quotes_double_the_quote(self) -> None:
        (text,) = args("quote_single_doubled")
        self.assertEqual((type(text), text.string_type, text.value, text.text), (Str, "single", "it's here", "'it''s here'"))

    def test_a_double_quoted_string_without_variables_is_a_constant(self) -> None:
        (text,) = args("quote_double_plain")
        self.assertEqual((type(text), text.string_type, text.value), (Str, "double", "plain text"))

    def test_double_quote_escapes_are_resolved(self) -> None:
        (text,) = args("quote_double_escapes")
        self.assertEqual(text.value, 'tab\there "quoted" back`tick')

    def test_an_expandable_string_lists_its_parts(self) -> None:
        (text,) = args("quote_double_variable")
        self.assertEqual((type(text), text.string_type, text.raw), (Expandable, "double", "hello $name and ${env:USERNAME}"))
        first, second = text.parts
        self.assertEqual((type(first), first.name, first.drive), (Variable, "name", None))
        self.assertEqual((second.name, second.drive), ("env:USERNAME", "env"))

    def test_a_sub_expression_inside_a_string_is_a_part(self) -> None:
        (text,) = args("quote_double_subexpression")
        (sub,) = text.parts
        self.assertIsInstance(sub, SubExpr)
        (pipeline,) = sub.statements
        plus = pipeline.elements[0].expression
        self.assertEqual((plus.operator, plus.left.value, plus.right.value), ("Plus", "1", "2"))
        (member_string,) = args("quote_double_member")
        (inner,) = member_string.parts
        self.assertIsInstance(inner, SubExpr)
        self.assertIsInstance(inner.statements[0].elements[0].expression, Member)

    def test_single_quoted_text_is_never_expanded(self) -> None:
        (text,) = args("quote_single_not_expanded")
        self.assertEqual((type(text), text.value), (Str, "$(not run) $x"))

    def test_here_strings(self) -> None:
        parsed = rec("here_string_single")
        self.assertEqual(parsed.tokens.here_strings, 1)
        first, second = stmts("here_string_single")[0].elements
        self.assertEqual((type(first.expression), first.expression.string_type, first.expression.value),
                         (Str, "here_single", "line one\nline two"))
        self.assertEqual(second.name_value, "Set-Content")
        double = stmts("here_string_double")[0].elements[0].expression
        self.assertEqual((type(double), double.string_type, double.parts[0].name), (Expandable, "here_double", "x"))
        self.assertEqual(rec("here_string_as_argument").tokens.here_strings, 1)

    def test_curly_quotes_are_real_quotes(self) -> None:
        (single,) = args("unicode_curly_single")
        self.assertEqual((type(single), single.string_type, single.value), (Str, "single", "hello"))
        (double,) = args("unicode_curly_double_plain")
        self.assertEqual((type(double), double.string_type, double.value), (Str, "double", "hello"))
        (variable,) = args("unicode_curly_double_variable")
        self.assertEqual((type(variable), variable.raw, variable.parts[0].name), (Expandable, "hello $x", "x"))
        (low,) = args("unicode_curly_low_double")
        self.assertEqual((type(low), low.value), (Str, "low"))

    def test_non_ascii_text_survives(self) -> None:
        self.assertEqual(args("unicode_accent")[0].value, "caf\u00e9")
        self.assertEqual(args("unicode_astral")[0].value, "\U0001f600")
        self.assertEqual(args("unicode_in_single_quotes")[0].value, "na\u00efve \u2013 dash")

    def test_numbers_are_numbers_with_their_value(self) -> None:
        (plain,) = args("number_plain")
        self.assertEqual((type(plain), plain.number_type, plain.value, plain.is_constant), (Num, "Int32", "5", True))
        _, maximum, _, minimum = args("number_hex_and_size")
        self.assertEqual((maximum.value, minimum.value, minimum.text), ("16", "1024", "1kb"))
        pi, negative = args("number_float_negative")
        self.assertEqual((type(pi), pi.number_type, pi.value), (Num, "Double", "3.14"))
        self.assertEqual((type(negative), negative.string_type, negative.value), (Str, "bareword", "-5"))


class ParameterTests(unittest.TestCase):
    def test_unicode_dashes_are_real_dashes(self) -> None:
        for name, dash in (("unicode_en_dash_param", "\u2013"), ("unicode_em_dash_param", "\u2014"),
                           ("unicode_hbar_param", "\u2015")):
            with self.subTest(name):
                parameter = args(name)[0]
                self.assertEqual((type(parameter), parameter.dash, parameter.text[0]), (Parameter, dash, dash))
        self.assertEqual(args("unicode_en_dash_param")[0].name, "Path")
        self.assertEqual(args("unicode_en_dash_param")[1].value, "C:\\x")

    def test_an_attached_argument_belongs_to_its_parameter(self) -> None:
        path, raw_parameter = args("param_attached")
        self.assertEqual((path.name, path.text, type(path.argument), path.argument.value), ("Path", "-Path:C:\\x", Str, "C:\\x"))
        self.assertEqual((raw_parameter.name, type(raw_parameter.argument), raw_parameter.argument.name), ("Raw", Variable, "true"))
        attached = args("unicode_en_dash_attached")[0]
        self.assertEqual((attached.dash, attached.name, attached.argument.value), ("\u2013", "Path", "C:\\x"))

    def test_a_colon_then_a_space_still_binds_the_next_word(self) -> None:
        (parameter,) = args("param_attached_space")
        self.assertEqual((parameter.name, parameter.argument.value), ("Path", "C:\\x"))

    def test_a_detached_value_is_a_separate_element(self) -> None:
        parameter, value = args("param_first_number")
        self.assertEqual((parameter.name, parameter.argument, type(value), value.value), ("First", None, Num, "3"))

    def test_short_names_are_kept_as_typed(self) -> None:
        self.assertEqual([e.name for e in args("param_short_names")], ["rec", "fo"])

    def test_a_double_dash_word_is_an_argument_not_a_parameter(self) -> None:
        log, long_flag, short, count = args("param_double_dash")
        self.assertEqual((type(log), log.value), (Str, "log"))
        self.assertEqual((type(long_flag), long_flag.string_type, long_flag.value), (Str, "bareword", "--oneline"))
        self.assertEqual((type(short), short.name, short.argument), (Parameter, "n", None))
        self.assertEqual((type(count), count.value), (Num, "5"))

    def test_a_negative_number_after_a_parameter(self) -> None:
        parameter, value = args("param_negative_number")
        self.assertEqual((parameter.name, type(value), value.value), ("Minimum", Str, "-5"))

    def test_stop_parsing_is_visible_in_the_command_and_the_tokens(self) -> None:
        parsed = rec("stop_parsing")
        self.assertEqual(parsed.tokens.stop_parsing, 1)
        command = cmd("stop_parsing")
        self.assertTrue(command.stop_parsing)
        marker, rest = command.elements
        self.assertEqual((marker.value, marker.string_type, rest.value), ("--%", "bareword", "/c dir"))
        piped = rec("stop_parsing_pipe")
        self.assertEqual([c.name_value for c in piped.commands()], ["cmd", "Out-Null"])
        self.assertTrue(piped.commands()[0].stop_parsing)
        self.assertFalse(piped.commands()[1].stop_parsing)

    def test_a_quoted_stop_parsing_marker_is_only_text(self) -> None:
        self.assertEqual(rec("stop_parsing_quoted_is_text").tokens.stop_parsing, 0)
        command = cmd("stop_parsing_quoted_is_text")
        self.assertFalse(command.stop_parsing)
        self.assertEqual((command.elements[0].string_type, command.elements[0].value), ("single", "--%"))

    def test_splatting(self) -> None:
        (splat,) = args("splat_bare")
        self.assertEqual((type(splat), splat.name, splat.text), (Splat, "args", "@args"))
        first, second = stmts("splat_after_assignment")
        self.assertEqual((type(first), first.known, first.ast), (Other, True, "AssignmentStatementAst"))
        self.assertEqual(type(second.elements[0].elements[0]), Splat)

    def test_copy_item_with_a_parameter_in_the_middle(self) -> None:
        elements = args("param_in_the_middle")
        self.assertEqual([type(e).__name__ for e in elements], ["Str", "Parameter", "Str", "Parameter"])


class ExpressionTests(unittest.TestCase):
    def test_scoped_and_special_variables(self) -> None:
        names = [(v.name, v.drive) for v in args("variables_scoped")]
        self.assertEqual(names, [("env:TEMP", "env"), ("script:x", None), ("global:y", None), ("my var", None)])
        self.assertEqual([v.name for v in args("variables_special")], ["true", "false", "null", "_", "args", "PSItem"])

    def test_arrays_and_hashtables(self) -> None:
        (literal,) = args("array_literal")
        self.assertEqual((type(literal), [n.value for n in literal.items]), (ArrayLit, ["1", "2", "3"]))
        (expression,) = args("array_expression")
        self.assertEqual(type(expression), ArrayExpr)
        self.assertEqual(type(expression.statements[0].elements[0].expression), ArrayLit)
        (table,) = args("hashtable_literal")
        self.assertEqual([pair.key.value for pair in table.pairs], ["a", "b", "c"])
        self.assertEqual(table.pairs[1].value.elements[0].expression.value, "two")
        self.assertEqual(type(table.pairs[2].value.elements[0].expression), ArrayExpr)
        (empty,) = args("hashtable_empty")
        self.assertEqual((type(empty), empty.pairs), (Hashtable, ()))
        self.assertEqual(args("array_empty")[0].statements, ())

    def test_parentheses_and_sub_expressions_hold_commands(self) -> None:
        (paren,) = args("paren_command")
        self.assertIsInstance(paren, Paren)
        self.assertEqual(paren.pipeline.elements[0].name_value, "Get-Date")
        self.assertEqual([c.name_value for c in rec("paren_command").commands()], ["Write-Output", "Get-Date"])
        (sub,) = args("subexpression_command")
        self.assertEqual((type(sub), sub.statements[0].elements[0].name_value), (SubExpr, "Get-Date"))

    def test_script_blocks_nest(self) -> None:
        names = [c.name_value for c in rec("scriptblock_nested").commands()]
        self.assertEqual(names, ["Get-ChildItem", "ForEach-Object", "Get-Content", "ForEach-Object"])
        outer = args("scriptblock_nested", 1)[0]
        self.assertIsInstance(outer, ScriptBlock)
        inner_command = outer.statements[0].elements[0]
        self.assertEqual(inner_command.name_value, "Get-Content")
        self.assertIsInstance(inner_command.elements[0], Member)
        self.assertIsInstance(args("scriptblock_nested", 3)[0], ScriptBlock)
        self.assertEqual(cmd("scriptblock_percent", 0).name_value, "%")
        self.assertEqual(cmd("scriptblock_job").elements[0].statements[0].elements[0].name_value, "Get-Date")

    def test_a_braces_argument_is_a_script_block_not_text(self) -> None:
        (block,) = args("scriptblock_as_argument")
        self.assertEqual(type(block), ScriptBlock)
        self.assertEqual(rec("scriptblock_as_argument").commands()[1].name_value, "a")

    def test_member_access_and_methods(self) -> None:
        (member,) = args("member_access")
        self.assertEqual((type(member), member.target.name, member.member.value, member.static), (Member, "x", "Name", False))
        static = only_expression("member_static")
        self.assertEqual((type(static), static.static, type(static.target), static.target.type, static.member.value),
                         (Member, True, TypeLiteral, "System.IO.Path", "DirectorySeparatorChar"))
        call = only_expression("method_static")
        self.assertEqual((type(call), call.static, call.target.type, call.member.value, [a.value for a in call.arguments]),
                         (MethodCall, True, "System.IO.File", "Delete", ["C:\\x"]))
        instance = only_expression("method_instance")
        self.assertEqual((type(instance), instance.static, instance.member.value, instance.arguments), (MethodCall, False, "Delete", ()))
        self.assertEqual(type(instance.target), Paren)
        self.assertEqual(instance.target.pipeline.elements[0].name_value, "Get-Item")
        string_call = only_expression("method_on_string")
        self.assertEqual((type(string_call.target), string_call.target.value, string_call.member.value), (Str, "abc", "ToUpper"))

    def test_a_method_chain_keeps_every_link(self) -> None:
        outer = only_expression("method_chain_with_args")
        self.assertEqual((type(outer), outer.member.value, outer.arguments[0].value), (MethodCall, "ExpandString", "x"))
        link = outer.target
        self.assertEqual((type(link), link.member.value, type(link.target), link.target.name), (Member, "InvokeCommand", Variable, "ExecutionContext"))

    def test_type_literals_and_casts(self) -> None:
        cast = only_expression("convert_string")
        self.assertEqual((type(cast), cast.type, cast.child.value), (Convert, "int", "5"))
        inner = paren_expression(args("convert_in_paren")[0])
        self.assertEqual((type(inner), inner.type), (Convert, "int"))
        (text,) = args("type_literal_argument")             # in argument position [int] is only text
        self.assertEqual((type(text), text.string_type, text.value), (Str, "bareword", "[int]"))
        reflection = only_expression("reflection_stand_in")
        self.assertEqual((type(reflection), reflection.member.value, reflection.arguments[0].value),
                         (MethodCall, "GetType", "System.Example.Type"))
        self.assertEqual((reflection.target.member.value, reflection.target.target.type), ("Assembly", "Ref"))

    def test_scriptblock_create_is_a_visible_static_call(self) -> None:
        call = only_expression("scriptblock_create")
        self.assertEqual((type(call), call.static, call.target.type, call.member.value, call.arguments[0].value),
                         (MethodCall, True, "ScriptBlock", "Create", "Get-Date"))

    def test_indexing(self) -> None:
        (index,) = args("index_variable")
        self.assertEqual((type(index), index.target.name, index.index.value), (Index, "a", "0"))
        outer = only_expression("index_paren")
        self.assertEqual((type(outer), type(outer.target), outer.index.value), (Index, Paren, "0"))

    def test_unary_and_binary_operators_name_themselves(self) -> None:
        self.assertEqual(self._paren_arg("unary_not").operator, "Not")
        self.assertEqual(self._paren_arg("unary_not").child.name, "true")
        self.assertEqual(self._paren_arg("unary_exclaim").operator, "Exclaim")
        comma = self._paren_arg("unary_comma")            # a leading comma makes a one-item array
        self.assertEqual((type(comma), [item.value for item in comma.items]), (ArrayLit, ["1"]))
        self.assertEqual(self._paren_arg("unary_join").operator, "Join")
        self.assertEqual(only_expression("unary_increment").operator, "PostfixPlusPlus")
        self.assertEqual(self._paren_arg("binary_plus").operator, "Plus")
        self.assertEqual(self._paren_arg("binary_format").operator, "Format")
        self.assertEqual(self._paren_arg("binary_split").operator, "Isplit")
        self.assertEqual(self._paren_arg("binary_is").operator, "Is")
        self.assertEqual(self._paren_arg("binary_and").operator, "And")
        self.assertEqual(only_expression("binary_range").operator, "DotDot")

    def _paren_arg(self, name: str):
        (paren,) = args(name)
        return paren_expression(paren)

    def test_a_replace_feeding_set_content(self) -> None:
        pipeline = stmts("binary_replace_pipe")[0]
        first, second = pipeline.elements
        self.assertEqual((type(first), type(first.expression), first.expression.operator), (ExprElement, Binary, "Ireplace"))
        self.assertEqual(type(first.expression.left), Paren)
        self.assertEqual([i.value for i in first.expression.right.items], ["a", "b"])
        self.assertEqual((second.name_value, [getattr(e, "name", getattr(e, "value", None)) for e in second.elements]),
                         ("Set-Content", ["NoNewline", "Encoding", "ascii", "C:\\x"]))

    def test_an_expression_can_start_a_pipeline(self) -> None:
        first, second = stmts("expression_first_element")[0].elements
        self.assertEqual((type(first), type(first.expression), second.name_value), (ExprElement, Paren, "Out-Null"))
        string_first = stmts("expression_string_first")[0].elements[0]
        self.assertEqual((type(string_first.expression), string_first.expression.operator), (Binary, "Format"))

    def test_using_scope_and_other_expressions_the_reader_does_not_describe(self) -> None:
        (using,) = nodes_of("using_scope", Other)
        self.assertEqual((using.ast, using.known, using.kind, using.text), ("UsingExpressionAst", True, "other", "$using:x"))

    def test_wildcards_are_barewords(self) -> None:
        values = [(e.string_type, e.value) if isinstance(e, Str) else e.name for e in args("wildcard_arguments")]
        self.assertEqual(values, ["Filter", ("bareword", "*.txt"), ("bareword", "?"), ("bareword", "~")])


class StatementTests(unittest.TestCase):
    def test_statements_the_reader_does_not_describe_show_by_type_name(self) -> None:
        for name, ast in (("stmt_if", "IfStatementAst"), ("stmt_foreach", "ForEachStatementAst"),
                          ("stmt_for", "ForStatementAst"), ("stmt_while", "WhileStatementAst"),
                          ("stmt_do_while", "DoWhileStatementAst"), ("stmt_switch", "SwitchStatementAst"),
                          ("stmt_try", "TryStatementAst"), ("stmt_function", "FunctionDefinitionAst"),
                          ("stmt_exit", "ExitStatementAst"), ("stmt_throw", "ThrowStatementAst"),
                          ("stmt_return", "ReturnStatementAst"), ("stmt_break", "BreakStatementAst"),
                          ("stmt_class", "TypeDefinitionAst"), ("stmt_enum", "TypeDefinitionAst"),
                          ("stmt_data", "DataStatementAst"), ("assign_constant", "AssignmentStatementAst"),
                          ("assign_command", "AssignmentStatementAst"), ("attributed_assignment", "AssignmentStatementAst")):
            with self.subTest(name):
                (statement,) = stmts(name)
                self.assertEqual((type(statement), statement.ast, statement.known, statement.kind), (Other, ast, True, "other"))
                self.assertTrue(statement.text)
        self.assertEqual(stmts("assign_command")[0].text, "$x = Get-Date")

    def test_a_trap_is_kept_beside_the_command(self) -> None:
        pipeline, trap = stmts("stmt_trap")
        self.assertEqual((type(pipeline), pipeline.elements[0].name_value), (Pipeline, "Get-Date"))
        self.assertEqual((type(trap), trap.ast), (Other, "TrapStatementAst"))

    def test_a_param_block_a_using_and_requires_are_extras(self) -> None:
        extras = rec("stmt_param_block").script.extras
        self.assertEqual([(e.ast, e.known) for e in extras], [("ParamBlockAst", True)])
        self.assertEqual(rec("stmt_param_block").script.statements, ())
        self.assertEqual([e.ast for e in rec("stmt_using_namespace").script.extras], ["UsingStatementAst"])
        requires = rec("stmt_requires")
        self.assertTrue(requires.script.requires)
        self.assertEqual(requires.tokens.comments, (Comment("#requires -Version 5", False),))
        self.assertFalse(rec("basic_get_date").script.requires)
        self.assertEqual(rec("stmt_param_block_then_command").script.extras[0].ast, "ParamBlockAst")
        self.assertEqual(rec("stmt_param_block_then_command").commands()[0].name_value, "Get-Date")

    def test_named_blocks_are_listed_with_their_names(self) -> None:
        blocks = rec("stmt_begin_process_end").script.blocks
        self.assertEqual([(b.name, b.unnamed) for b in blocks], [("begin", False), ("process", False), ("end", False)])
        self.assertEqual([b.name for b in rec("stmt_dynamicparam").script.blocks], ["dynamicparam"])
        self.assertEqual([(b.name, b.unnamed) for b in rec("basic_get_date").script.blocks], [("end", True)])

    def test_several_statements(self) -> None:
        for name in ("multi_semicolon", "multi_newline", "multi_crlf"):
            with self.subTest(name):
                first, second = stmts(name)
                self.assertEqual((first.elements[0].name_value, second.elements[0].name_value), ("Get-Date", "Get-Location"))

    def test_an_assignment_inside_parentheses_is_still_visible(self) -> None:
        (paren,) = args("assign_paren")
        self.assertEqual((type(paren.pipeline), paren.pipeline.ast), (Other, "AssignmentStatementAst"))

    def test_the_empty_command_has_no_statements(self) -> None:
        for name in ("empty_command", "whitespace_only", "comment_only"):
            with self.subTest(name):
                parsed = rec(name)
                self.assertTrue(parsed.ok)
                self.assertEqual((parsed.script.statements, parsed.script.extras), ((), ()))

    def test_a_pipeline_of_several_commands(self) -> None:
        pipeline = stmts("pipeline_long")[0]
        self.assertEqual([e.name_value for e in pipeline.elements], ["Get-Process", "Where-Object", "Select-Object"])
        self.assertEqual([getattr(e, "value", getattr(e, "name", None)) for e in pipeline.elements[2].elements][:2], ["First", "3"])

    def test_dangerous_shapes_are_plainly_visible(self) -> None:
        self.assertEqual(cmd("iex_alias").name_value, "iex")
        self.assertEqual(cmd("iex_concatenated").name_value, "Invoke-Expression")
        self.assertIsInstance(args("iex_concatenated")[0], Paren)
        encoded = cmd("encoded_command_stand_in")
        self.assertEqual((encoded.name_value, encoded.elements[0].name, encoded.elements[1].value), ("powershell", "EncodedCommand", "aGk="))
        runas = args("start_process_runas")
        self.assertEqual([getattr(e, "name", getattr(e, "value", None)) for e in runas], ["Verb", "RunAs", "FilePath", "notepad"])
        com = args("com_object")
        self.assertEqual((com[0].name, com[1].value), ("ComObject", "WScript.Shell"))
        self.assertEqual(cmd("schtasks_create").elements[0].value, "/create")
        self.assertEqual(cmd("download_stand_in").name_value, "iwr")
        self.assertEqual(cmd("curl_exe").name_value, "curl.exe")
        cim = args("cim_method")
        self.assertEqual(type(cim[-1]), Hashtable)
        self.assertEqual(cmd("registry_set").elements[1].value, "HKCU:\\Software\\Test")


class CommentAndTokenTests(unittest.TestCase):
    def test_comments_are_listed(self) -> None:
        self.assertEqual(rec("comment_trailing").tokens.comments, (Comment("# trailing comment", False),))
        self.assertEqual(rec("comment_block_inside").tokens.comments, (Comment("<# hidden #>", True),))
        self.assertEqual(rec("comment_block_multiline").tokens.comments, (Comment("<#\na note\n#>", True),))
        self.assertEqual(rec("comment_only").tokens.comments, (Comment("# only a comment", False),))
        self.assertEqual(rec("basic_get_date").tokens.comments, ())
        self.assertEqual([type(e) for e in args("comment_block_inside")], [Parameter, Str])

    def test_backtick_line_breaks_are_counted(self) -> None:
        self.assertEqual(rec("backtick_newline").tokens.backtick_newlines, 1)
        self.assertEqual(rec("backtick_crlf").tokens.backtick_newlines, 1)
        self.assertEqual(rec("basic_get_date").tokens.backtick_newlines, 0)
        self.assertEqual(rec("backtick_in_argument").tokens.backtick_newlines, 0)
        self.assertEqual([getattr(e, "name", None) for e in args("backtick_newline")], ["Force"])

    def test_a_backtick_at_the_end_is_incomplete(self) -> None:
        parsed = rec("backtick_at_end")
        self.assertEqual((parsed.ok, parsed.incomplete, parsed.errors), (False, True, ("IncompleteString",)))

    def test_here_strings_are_counted(self) -> None:
        self.assertEqual(rec("here_string_double").tokens.here_strings, 1)
        self.assertEqual(rec("quote_double_plain").tokens.here_strings, 0)


class RedirectionTests(unittest.TestCase):
    def test_redirections_name_their_stream_and_target(self) -> None:
        expected = {
            "redirect_out": ("file", "Output", None, False, ">"),
            "redirect_append": ("file", "Output", None, True, ">>"),
            "redirect_error_file": ("file", "Error", None, False, "2>"),
            "redirect_all_file": ("file", "All", None, False, "*>"),
            "redirect_error_null": ("file", "Error", None, False, "2>"),
            "redirect_merge_error": ("merge", "Error", "Output", False, "2>&1"),
            "redirect_information_merge": ("merge", "Information", "Output", False, "6>&1"),
        }
        for name, shape in expected.items():
            with self.subTest(name):
                (redirection,) = cmd(name).redirections
                self.assertEqual((redirection.form, redirection.stream, redirection.to_stream, redirection.append,
                                  redirection.operator), shape)
        self.assertEqual(cmd("redirect_out").redirections[0].target.value, "C:\\Users\\me\\out.txt")
        self.assertEqual(cmd("redirect_error_null").redirections[0].target.name, "null")
        self.assertIsNone(cmd("redirect_merge_error").redirections[0].target)

    def test_two_redirections_on_one_command(self) -> None:
        first, second = cmd("redirect_two_on_one").redirections
        self.assertEqual((first.operator, second.operator), (">", "2>&1"))

    def test_a_redirection_on_an_expression(self) -> None:
        element = stmts("redirect_on_expression")[0].elements[0]
        self.assertEqual((type(element), element.expression.value), (ExprElement, "text"))
        (redirection,) = element.redirections
        self.assertEqual((redirection.operator, redirection.target.value), (">", "C:\\Users\\me\\t.txt"))

    def test_a_command_without_redirections(self) -> None:
        self.assertEqual(cmd("basic_get_date").redirections, ())


class ErrorTests(unittest.TestCase):
    def test_parse_errors_come_back_with_their_ids(self) -> None:
        expected = {
            "error_unclosed_double_quote": (("TerminatorExpectedAtEndOfString",), True),
            "error_unclosed_single_quote": (("TerminatorExpectedAtEndOfString",), True),
            "error_unclosed_paren": (("ExpectedValueExpression", "MissingEndParenthesisInExpression"), True),
            "error_unclosed_brace": (("MissingEndCurlyBrace",), True),
            "error_unclosed_here_string": (("TerminatorExpectedAtEndOfString",), True),
            "error_dangling_operator": (("ExpectedValueExpression",), True),
            "error_missing_member": (("MissingPropertyName",), True),
            "error_stray_paren": (("UnexpectedToken",), False),
            "error_background_ampersand": (("AmpersandNotAllowed",), False),
            "error_ampersand_between": (("AmpersandNotAllowed",), False),
            "error_and_and": (("InvalidEndOfLine",), False),
            "error_empty_pipe_element": (("EmptyPipeElement",), False),
        }
        for name, (ids, incomplete) in expected.items():
            with self.subTest(name):
                parsed = rec(name)
                self.assertEqual((parsed.errors, parsed.incomplete, parsed.ok), (ids, incomplete, False))

    def test_a_command_that_reads_clean_is_ok(self) -> None:
        for name in ("basic_get_date", "stmt_if", "comment_trailing", "redirect_out", "registry_set"):
            self.assertTrue(rec(name).ok, name)

    def test_a_tree_still_comes_back_beside_the_errors(self) -> None:
        self.assertEqual(rec("error_unclosed_double_quote").commands()[0].name_value, "Write-Output")
        self.assertEqual(rec("error_unclosed_here_string").tokens.here_strings, 1)

    def test_features_of_newer_powershell_are_errors_not_silence(self) -> None:
        for name in ("error_ternary_not_in_5", "error_null_coalesce_not_in_5"):
            self.assertFalse(rec(name).ok, name)


class DepthTests(unittest.TestCase):
    def test_a_node_nested_too_deep_shows_as_unknown(self) -> None:
        for name, ast in (("nested_parens_deep", "PipelineAst"), ("nested_scriptblocks_deep", None)):
            with self.subTest(name):
                unknown = [n for n in nodes_of(name, Other) if not n.known]
                self.assertEqual(len(unknown), 1)
                self.assertEqual((unknown[0].kind, unknown[0].text != ""), ("unknown", True))
                if ast:
                    self.assertEqual(unknown[0].ast, ast)
        self.assertEqual([n for n in nodes_of("nested_scriptblocks_deep", Command) if n.name_value is None].__len__() > 0, True)

    def test_shallow_commands_have_no_unknown_nodes(self) -> None:
        for name in ("scriptblock_nested", "pipeline_long", "hashtable_literal"):
            self.assertEqual([n for n in nodes_of(name, Other) if not n.known], [], name)


# --------------------------------------------------------------------------
# The strict loader
# --------------------------------------------------------------------------

class StrictLoadTests(unittest.TestCase):
    def reason(self, document) -> str:
        text = document if isinstance(document, str) else json.dumps(document)
        with self.assertRaises(ParseProblem) as caught:
            parse.load(text)
        return caught.exception.reason

    def first_command(self, document: dict) -> dict:
        return document["script"]["blocks"][0]["statements"][0]["elements"][0]

    def test_not_json_is_bad_json(self) -> None:
        for text in ("", "not json", "{", "[1,", "NaN", '{"v": NaN}', "Infinity", "\x00"):
            self.assertEqual(self.reason(text), "bad_json", text)
        with self.assertRaises(ParseProblem) as caught:
            parse.load(b"{}")           # type: ignore[arg-type]
        self.assertEqual(caught.exception.reason, "bad_json")

    def test_the_top_level_must_be_an_object_of_this_version(self) -> None:
        for document in ([], '"x"', 5, None, {}, {"v": 2}, {"v": True}, {"v": "1"}, {"v": 1.0, "fatal": "x"}):
            self.assertEqual(self.reason(document), "bad_shape", document)

    def test_a_fatal_answer_is_script_failed(self) -> None:
        self.assertEqual(self.reason({"v": 1, "fatal": "ArgumentException: x"}), "script_failed")

    def test_an_unknown_top_level_field_is_refused(self) -> None:
        document = raw("basic_get_date")
        document["extra"] = 1
        self.assertEqual(self.reason(document), "bad_shape")

    def test_a_missing_top_level_field_is_refused(self) -> None:
        for key in ("incomplete", "error_count", "errors", "tokens", "script"):
            document = raw("basic_get_date")
            del document[key]
            self.assertEqual(self.reason(document), "bad_shape", key)

    def test_error_fields_are_checked(self) -> None:
        document = raw("error_stray_paren")
        document["error_count"] = 2
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("error_stray_paren")
        document["errors"] = ["has space"]
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("error_stray_paren")
        document["errors"] = [5]
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("basic_get_date")
        document["incomplete"] = True                    # incomplete with no error is a lie
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("basic_get_date")
        document["incomplete"] = 1
        self.assertEqual(self.reason(document), "bad_shape")

    def test_token_facts_are_checked(self) -> None:
        for change in ({"count": -1}, {"count": "3"}, {"count": True}, {"stop_parsing": 1.5}, {"comments": {}},
                       {"comments": [{"text": "x"}]}, {"comments": [{"text": "x", "block": 1}]},
                       {"comments": [{"text": 1, "block": True}]}, {"extra": 1}):
            document = raw("comment_trailing")
            document["tokens"].update(change)
            self.assertEqual(self.reason(document), "bad_shape", change)
        document = raw("comment_trailing")
        del document["tokens"]["here_strings"]
        self.assertEqual(self.reason(document), "bad_shape")

    def test_an_unknown_kind_is_refused(self) -> None:
        document = raw("basic_path_force")
        self.first_command(document)["elements"][1]["kind"] = "teleport"
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("basic_path_force")
        self.first_command(document)["kind"] = 5
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("basic_path_force")
        del self.first_command(document)["elements"][1]["kind"]
        self.assertEqual(self.reason(document), "bad_shape")

    def test_an_unknown_or_missing_field_on_any_node_kind_is_refused(self) -> None:
        samples = {}
        for name in COMMANDS:
            for node in _json_nodes(raw(name)["script"]):
                samples.setdefault(node["kind"], name)
        self.assertGreaterEqual(len(samples), 25)
        for kind, name in samples.items():
            if kind == "script_block":
                continue                                  # the script block is the root: tested below
            for mutation in ("add", "drop"):
                document = raw(name)
                node = next(n for n in _json_nodes(document["script"]) if n["kind"] == kind)
                if mutation == "add":
                    node["surprise"] = 1
                else:
                    del node[next(key for key in node if key != "kind")]
                with self.subTest(kind=kind, mutation=mutation):
                    self.assertEqual(self.reason(document), "bad_shape")
        for mutation in ("add", "drop"):
            document = raw("scriptblock_as_argument")
            node = document["script"]
            if mutation == "add":
                node["surprise"] = 1
            else:
                del node["requires"]
            self.assertEqual(self.reason(document), "bad_shape")

    def test_an_other_node_has_exactly_ast_and_text(self) -> None:
        document = raw("stmt_if")
        statement = document["script"]["blocks"][0]["statements"][0]
        for change in ({"extra": 1}, {"ast": 5}, {"ast": "not valid!"}, {"text": 5}):
            copy = json.loads(json.dumps(document))
            copy["script"]["blocks"][0]["statements"][0].update(change)
            self.assertEqual(self.reason(copy), "bad_shape", change)
        del statement["ast"]
        self.assertEqual(self.reason(document), "bad_shape")

    def test_the_wrong_value_type_is_refused(self) -> None:
        for name, kind, key, value in (("quote_double_plain", "string", "value", 5), ("quote_double_plain", "string", "text", None),
                                       ("number_plain", "number", "value", 5), ("variables_scoped", "variable", "drive", 5),
                                       ("variables_scoped", "variable", "name", None), ("member_access", "member", "static", 1),
                                       ("basic_path_force", "parameter", "name", 5),
                                       ("basic_get_date", "command", "name_constant", "yes"),
                                       ("basic_get_date", "command", "elements", {}),
                                       ("basic_get_date", "pipeline", "background", 0),
                                       ("basic_get_date", "pipeline", "elements", "x"),
                                       ("hashtable_literal", "hashtable", "pairs", {}),
                                       ("unary_not", "unary", "operator", 5), ("unary_not", "unary", "operator", "not valid"),
                                       ("binary_plus", "binary", "operator", ""),
                                       ("convert_string", "convert", "type", 5)):
            document = raw(name)
            node = next(n for n in _json_nodes(document["script"]) if n["kind"] == kind)
            node[key] = value
            with self.subTest(name=name, key=key, value=value):
                self.assertEqual(self.reason(document), "bad_shape")

    def test_an_enum_field_must_be_one_of_its_words(self) -> None:
        for name, kind, key in (("quote_double_plain", "string", "string_type"), ("basic_get_date", "command", "invocation"),
                                ("redirect_out", "redirection", "form"), ("redirect_out", "redirection", "stream"),
                                ("redirect_merge_error", "redirection", "to_stream")):
            document = raw(name)
            node = next(n for n in _json_nodes(document["script"]) if n["kind"] == kind)
            node[key] = "other:Something"
            with self.subTest(key=key):
                self.assertEqual(self.reason(document), "bad_shape")
        document = raw("stmt_begin_process_end")
        document["script"]["blocks"][0]["name"] = "finally"
        self.assertEqual(self.reason(document), "bad_shape")

    def test_a_node_in_the_wrong_place_is_refused(self) -> None:
        document = raw("basic_get_date")
        element = document["script"]["blocks"][0]["statements"][0]["elements"][0]
        document["script"]["blocks"][0]["statements"][0]["elements"] = [raw("quote_double_plain")["script"]]
        self.assertEqual(self.reason(document), "bad_shape")                # a script block is no pipeline element
        document = raw("basic_get_date")
        document["script"]["blocks"][0]["statements"] = [element]            # a command is no statement
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("basic_get_date")
        document["script"] = element
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("basic_path_force")
        self.first_command(document)["elements"].append(self.first_command(raw("basic_get_date")))   # a command is no argument
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("paren_command")
        paren = self.first_command(document)["elements"][0]
        paren["pipeline"] = {"kind": "string", "text": "x", "string_type": "single", "value": "x"}
        self.assertEqual(self.reason(document), "bad_shape")

    def test_a_command_must_not_lie_about_a_constant_name(self) -> None:
        document = raw("amp_variable")
        self.first_command(document)["name_constant"] = True
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("basic_get_date")
        self.first_command(document)["name_constant"] = False
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("basic_get_date")
        self.first_command(document)["name_text"] = "Something-Else"
        self.assertEqual(self.reason(document), "bad_shape")

    def test_a_hashtable_pair_has_exactly_key_and_value(self) -> None:
        document = raw("hashtable_literal")
        table = next(n for n in _json_nodes(document["script"]) if n["kind"] == "hashtable")
        table["pairs"][0]["extra"] = 1
        self.assertEqual(self.reason(document), "bad_shape")
        document = raw("hashtable_literal")
        table = next(n for n in _json_nodes(document["script"]) if n["kind"] == "hashtable")
        table["pairs"][0]["value"] = table["pairs"][0]["key"]       # a value is a statement, not a string
        self.assertEqual(self.reason(document), "bad_shape")

    def test_a_block_has_exactly_its_fields(self) -> None:
        for change in ({"extra": 1}, {"unnamed": 1}, {"statements": {}}):
            document = raw("basic_get_date")
            document["script"]["blocks"][0].update(change)
            self.assertEqual(self.reason(document), "bad_shape", change)

    def test_extras_may_only_be_unread_nodes(self) -> None:
        document = raw("stmt_param_block")
        document["script"]["extras"] = [raw("quote_double_plain")["script"]]
        self.assertEqual(self.reason(document), "bad_shape")

    def test_a_tree_nested_too_deep_is_refused(self) -> None:
        node = {"kind": "string", "text": "x", "string_type": "single", "value": "x"}
        for _ in range(parse.MAX_DEPTH + 2):
            node = {"kind": "paren", "text": "(x)", "pipeline": {"kind": "pipeline", "text": "x", "background": False,
                                                                 "elements": [{"kind": "expression", "text": "x", "expression": node,
                                                                               "redirections": []}]}}
        document = raw("basic_get_date")
        document["script"]["blocks"][0]["statements"] = [{"kind": "pipeline", "text": "x", "background": False,
                                                          "elements": [{"kind": "expression", "text": "x", "expression": node,
                                                                        "redirections": []}]}]
        self.assertEqual(self.reason(document), "too_deep")

    def test_a_very_deep_document_is_too_deep_not_a_crash(self) -> None:
        self.assertEqual(self.reason("[" * 5000 + "]" * 5000), "too_deep")

    def test_a_loaded_tree_is_frozen_and_hides_its_text_in_its_repr(self) -> None:
        parsed = rec("amp_single_quoted_name")
        command = parsed.commands()[0]
        for thing in (parsed, parsed.script, command, command.name, parsed.tokens):
            with self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(thing, "text" if hasattr(thing, "text") else "count", "x")
        for thing in (parsed, parsed.script, command, command.name, parsed.tokens):
            self.assertNotIn("Get-Date", repr(thing))
        self.assertEqual(repr(parsed), "Parsed(0 errors)")
        self.assertNotIn("trailing", repr(rec("comment_trailing").tokens.comments))
        self.assertNotIn("trailing", repr(rec("comment_trailing")))
        self.assertNotIn("Get-Date", repr(rec("stmt_if").script.statements[0]))


def _json_nodes(value):
    """Every JSON object with a "kind" in a decoded document, nested ones too."""
    if isinstance(value, dict):
        if "kind" in value:
            yield value
        for item in value.values():
            yield from _json_nodes(item)
    elif isinstance(value, list):
        for item in value:
            yield from _json_nodes(item)


# --------------------------------------------------------------------------
# Starting the helper: a fake process
# --------------------------------------------------------------------------

class FakeRunner:
    """A fake process: records how it was asked to start and answers with a canned ProcessResult."""

    def __init__(self, result: parse.ProcessResult | None = None, *, answer: str | None = None) -> None:
        self.result = result or parse.ProcessResult(0, (answer or "").encode("ascii"))
        self.calls: list[dict] = []

    def __call__(self, argv, stdin, *, env, timeout, cap, cwd=None):
        self.calls.append({"argv": list(argv), "stdin": stdin, "env": dict(env), "timeout": timeout, "cap": cap, "cwd": cwd})
        return self.result


def serving(name: str) -> FakeRunner:
    return FakeRunner(answer=json.dumps(RECORDED["entries"][name]["json"]))


class ParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        exe = self.root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"not a program")                     # only its path matters: it is never started
        self.exe = str(exe)
        self.environ = {"SystemRoot": str(self.root), "PATH": "C:\\secret", "ANTHROPIC_API_KEY": "x"}

    def parser(self, runner, **kwargs) -> parse.PowerShellParser:
        return parse.PowerShellParser(runner=runner, environ=self.environ, **kwargs)

    def problem(self, parser: parse.PowerShellParser, command) -> str:
        with self.assertRaises(ParseProblem) as caught:
            parser.parse(command)
        return caught.exception.reason

    def test_parse_returns_what_the_script_said(self) -> None:
        runner = serving("alias_rm")
        parsed = self.parser(runner).parse(COMMANDS["alias_rm"])
        self.assertEqual(parsed.commands()[0].name_value, "rm")
        self.assertEqual(len(runner.calls), 1)

    def test_the_process_is_started_as_the_plan_says(self) -> None:
        runner = serving("unicode_en_dash_param")
        self.parser(runner).parse(COMMANDS["unicode_en_dash_param"])
        (call,) = runner.calls
        self.assertEqual(call["argv"], [self.exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned", "-File",
                                        str(parse.SCRIPT)])
        self.assertEqual(call["timeout"], 10.0)
        self.assertEqual(call["cap"], parse.MAX_OUTPUT_BYTES)
        self.assertEqual(call["cwd"], str(self.root))

    def test_the_command_goes_on_stdin_as_one_line_of_base64_utf8(self) -> None:
        command = COMMANDS["unicode_en_dash_param"]
        runner = serving("unicode_en_dash_param")
        self.parser(runner).parse(command)
        stdin = runner.calls[0]["stdin"]
        self.assertTrue(stdin.endswith(b"\n"))
        self.assertEqual(stdin.count(b"\n"), 1)
        self.assertTrue(stdin.isascii())
        self.assertEqual(base64.b64decode(stdin.strip()).decode("utf-8"), command)
        self.assertNotIn(command.encode("utf-8"), stdin)
        multi = serving("multi_newline")
        self.parser(multi).parse(COMMANDS["multi_newline"])
        self.assertEqual(multi.calls[0]["stdin"].count(b"\n"), 1)

    def test_the_environment_is_clean(self) -> None:
        runner = serving("basic_get_date")
        self.parser(runner).parse("Get-Date")
        env = runner.calls[0]["env"]
        self.assertEqual(set(env), {"SystemRoot", "windir", "SystemDrive"})
        self.assertEqual(env["SystemRoot"], str(self.root))
        self.assertNotIn("C:\\secret", env.values())

    def test_the_default_exe_is_windows_powershell_by_full_path(self) -> None:
        self.assertEqual(parse.powershell_exe({"SystemRoot": "C:\\Windows"}),
                         "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe")
        self.assertTrue(parse.powershell_exe({}).lower().endswith("system32\\windowspowershell\\v1.0\\powershell.exe"))
        self.assertEqual(parse.child_env({"SystemRoot": "C:\\Windows"}),
                         {"SystemRoot": "C:\\Windows", "windir": "C:\\Windows", "SystemDrive": "C:"})

    # --- every reason a command can be refused or a read can fail --------------------------------------------------

    def test_not_text(self) -> None:
        runner = FakeRunner()
        for value in (None, 5, b"Get-Date", ["Get-Date"]):
            self.assertEqual(self.problem(self.parser(runner), value), "not_text")
        self.assertEqual(runner.calls, [])

    def test_too_long(self) -> None:
        runner = FakeRunner()
        self.assertEqual(self.problem(self.parser(runner), "a" * 4001), "too_long")
        self.assertEqual(self.problem(self.parser(runner), "a" * 5000), "too_long")
        self.assertEqual(runner.calls, [])
        self.assertEqual(len(parse.check_command("a" * 4000)), 4000)        # 4,000 characters still passes
        self.assertEqual(len(parse.check_command("\u00e9" * 4000)), 8000)   # counted in characters, not bytes

    def test_nul(self) -> None:
        runner = FakeRunner()
        for command in ("\x00", "Get-Date\x00", "Get-\x00Date", "a\x00" * 3):
            self.assertEqual(self.problem(self.parser(runner), command), "nul", repr(command))
        self.assertEqual(runner.calls, [])

    def test_control_characters(self) -> None:
        runner = FakeRunner()
        for char in ("\x01", "\x07", "\x08", "\x0b", "\x0c", "\x1b", "\x1f", "\x7f", "\x80", "\x85", "\x9f"):
            self.assertEqual(self.problem(self.parser(runner), f"Get-Date{char}x"), "control", repr(char))
        self.assertEqual(runner.calls, [])

    def test_tab_cr_lf_are_allowed(self) -> None:
        self.assertEqual(parse.check_command("a\tb\r\nc\n"), b"a\tb\r\nc\n")

    def test_hidden_characters(self) -> None:
        runner = FakeRunner()
        for char in ("\u202e", "\u202a", "\u2066", "\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad", "\u200e",
                     "\u2028", "\u2029", "\U000e0041", "\U000e0001", "\u061c"):
            self.assertEqual(self.problem(self.parser(runner), f"Get-Date {char}-Force"), "hidden", repr(char))
        self.assertEqual(runner.calls, [])

    def test_what_loads_code_while_parsing_is_refused_before_anything_starts(self) -> None:
        runner = FakeRunner()
        for command in ("using module C:\\x\\m.psm1", "USING  Module \\\\host\\share\\m.psm1", "using <# a #> module x",
                        "# a\nusing assembly x.dll", "configuration Demo { Node localhost { } }",
                        "Get-Date; Configuration\nDemo\n{ }", "Import-DscResource -ModuleName x"):
            self.assertEqual(self.problem(self.parser(runner), command), "loads_code", command)
        self.assertEqual(runner.calls, [])
        for command in ("Get-Content C:\\x\\configuration.txt", "Get-Module", "Get-Content C:\\x\\using.txt"):
            self.assertFalse(parse.loads_code(command), command)

    def test_visible_unicode_is_not_hidden(self) -> None:
        for command in ("Get-ChildItem \u2013Path C:\\x", "Write-Output \u201chi\u201d", "Write-Output \U0001f600"):
            parse.check_command(command)

    def test_bad_text(self) -> None:
        runner = FakeRunner()
        for command in ("\ud800", "Get-Date \udc00", "a\ud83d"):
            self.assertEqual(self.problem(self.parser(runner), command), "bad_text", repr(command))
        self.assertEqual(runner.calls, [])

    def test_no_powershell(self) -> None:
        runner = FakeRunner()
        missing = parse.PowerShellParser(runner=runner, environ={"SystemRoot": str(self.root / "nowhere")})
        self.assertEqual(self.problem(missing, "Get-Date"), "no_powershell")
        self.assertEqual(runner.calls, [])
        folder = parse.PowerShellParser(runner=runner, exe=str(self.root), environ=self.environ)
        self.assertEqual(self.problem(folder, "Get-Date"), "no_powershell")

    def test_script_missing(self) -> None:
        runner = FakeRunner()
        parser = self.parser(runner, script=self.root / "gone.ps1")
        self.assertEqual(self.problem(parser, "Get-Date"), "script_missing")
        self.assertEqual(runner.calls, [])

    def test_script_changed_is_checked_before_every_start(self) -> None:
        copy = self.root / "copy.ps1"
        copy.write_bytes(parse.SCRIPT.read_bytes())
        runner = serving("basic_get_date")
        parser = self.parser(runner, script=copy)
        parser.parse("Get-Date")
        self.assertEqual(len(runner.calls), 1)
        copy.write_bytes(parse.SCRIPT.read_bytes() + b"\n# one more line\n")
        self.assertEqual(self.problem(parser, "Get-Date"), "script_changed")
        self.assertEqual(len(runner.calls), 1)                      # not started
        copy.write_bytes(parse.SCRIPT.read_bytes().replace(b"ParseInput", b"ParseInpuT"))
        self.assertEqual(self.problem(parser, "Get-Date"), "script_changed")
        copy.write_bytes(parse.SCRIPT.read_bytes())                 # put back: it runs again
        parser.parse("Get-Date")
        self.assertEqual(len(runner.calls), 2)

    def test_a_script_of_another_hash_is_refused_whatever_it_holds(self) -> None:
        runner = FakeRunner()
        parser = self.parser(runner, sha256="0" * 64)
        self.assertEqual(self.problem(parser, "Get-Date"), "script_changed")
        self.assertEqual(runner.calls, [])

    def test_timeout(self) -> None:
        runner = FakeRunner(parse.ProcessResult(None, b"", timed_out=True))
        self.assertEqual(self.problem(self.parser(runner), "Get-Date"), "timeout")

    def test_too_much_output(self) -> None:
        runner = FakeRunner(parse.ProcessResult(None, b"x" * 10, too_big=True))
        self.assertEqual(self.problem(self.parser(runner), "Get-Date"), "too_much_output")
        runner = FakeRunner(parse.ProcessResult(0, b"x" * (parse.MAX_OUTPUT_BYTES + 1)))
        self.assertEqual(self.problem(self.parser(runner), "Get-Date"), "too_much_output")

    def test_bad_output(self) -> None:
        for body in ("caf\u00e9".encode("utf-8"), b"\xff\xfe{}", json.dumps({"v": 1}).encode("utf-8") + b"\x80"):
            runner = FakeRunner(parse.ProcessResult(0, body))
            self.assertEqual(self.problem(self.parser(runner), "Get-Date"), "bad_output", body)

    def test_exit_code(self) -> None:
        for code in (1, 3, -1, 255, None):
            runner = FakeRunner(parse.ProcessResult(code, b"junk"))
            self.assertEqual(self.problem(self.parser(runner), "Get-Date"), "exit_code", code)
        good = json.dumps(RECORDED["entries"]["basic_get_date"]["json"]).encode("ascii")
        runner = FakeRunner(parse.ProcessResult(1, good))             # a good answer from a failed process is no answer
        self.assertEqual(self.problem(self.parser(runner), "Get-Date"), "exit_code")

    def test_script_failed(self) -> None:
        runner = FakeRunner(parse.ProcessResult(2, b'{"v":1,"fatal":"ArgumentException: x"}'))
        self.assertEqual(self.problem(self.parser(runner), "Get-Date"), "script_failed")
        runner = FakeRunner(parse.ProcessResult(0, b'{"v":1,"fatal":"x"}'))
        self.assertEqual(self.problem(self.parser(runner), "Get-Date"), "script_failed")

    def test_bad_json(self) -> None:
        for body in (b"", b"hello", b"{", b"NaN"):
            runner = FakeRunner(parse.ProcessResult(0, body))
            self.assertEqual(self.problem(self.parser(runner), "Get-Date"), "bad_json", body)

    def test_bad_shape(self) -> None:
        for body in (b"{}", b"[]", b'{"v":1}', b'{"v":2,"fatal":"x"}'):
            runner = FakeRunner(parse.ProcessResult(0, body))
            self.assertEqual(self.problem(self.parser(runner), "Get-Date"), "bad_shape", body)

    def test_start_failed(self) -> None:
        def failing(*args, **kwargs):
            raise ParseProblem("start_failed")
        self.assertEqual(self.problem(self.parser(failing), "Get-Date"), "start_failed")

    def test_too_deep_through_the_parser(self) -> None:
        text = "[" * 5000 + "]" * 5000
        runner = FakeRunner(parse.ProcessResult(0, text.encode("ascii")))
        self.assertEqual(self.problem(self.parser(runner), "Get-Date"), "too_deep")

    def test_every_reason_is_tested_here(self) -> None:
        tested = {"not_text", "too_long", "nul", "bad_text", "control", "hidden", "loads_code", "no_powershell", "script_missing",
                  "script_changed", "start_failed", "timeout", "exit_code", "too_much_output", "bad_output",
                  "script_failed", "bad_json", "bad_shape", "too_deep"}
        self.assertEqual(tested, set(parse.REASONS))

    def test_a_problem_never_carries_the_command(self) -> None:
        secret = "Get-Date \u202e SECRET-WORD-123"
        parser = self.parser(FakeRunner())
        with self.assertRaises(ParseProblem) as caught:
            parser.parse(secret)
        self.assertNotIn("SECRET-WORD", str(caught.exception))
        self.assertNotIn("SECRET-WORD", repr(caught.exception))
        self.assertEqual(str(caught.exception), "hidden")
        self.assertNotIn(self.exe, repr(parser))

    def test_the_raw_text_is_what_load_reads(self) -> None:
        runner = serving("alias_rm")
        text = self.parser(runner).raw(COMMANDS["alias_rm"])
        self.assertEqual(parse.load(text).commands()[0].name_value, "rm")


class RunProcessTests(unittest.TestCase):
    """The process runner on a harmless child (this Python), never PowerShell."""

    def run_child(self, code: str, stdin: bytes = b"", **kwargs) -> parse.ProcessResult:
        defaults = {"env": dict(os.environ), "timeout": 20.0, "cap": 1_000_000}
        defaults.update(kwargs)
        return parse.run_process([sys.executable, "-B", "-c", code], stdin, **defaults)

    def test_stdin_and_stdout(self) -> None:
        result = self.run_child("import sys; sys.stdout.buffer.write(sys.stdin.buffer.read().upper())", b"hello\n")
        self.assertEqual((result.returncode, result.stdout, result.timed_out, result.too_big), (0, b"HELLO\n", False, False))

    def test_the_exit_code(self) -> None:
        self.assertEqual(self.run_child("import sys; sys.exit(3)").returncode, 3)

    def test_a_slow_process_is_stopped_at_the_timeout(self) -> None:
        result = self.run_child("import time; time.sleep(60)", timeout=0.5)
        self.assertTrue(result.timed_out)
        self.assertIsNone(result.returncode)

    def test_output_over_the_cap_is_cut_and_the_process_stopped(self) -> None:
        result = self.run_child("import sys\nwhile True: sys.stdout.write('x' * 100000); sys.stdout.flush()", cap=5000)
        self.assertTrue(result.too_big)
        self.assertLessEqual(len(result.stdout), 5000)
        self.assertIsNone(result.returncode)

    def test_output_up_to_the_cap_is_kept(self) -> None:
        result = self.run_child("import sys; sys.stdout.write('y' * 5000)", cap=5000)
        self.assertEqual((result.returncode, len(result.stdout), result.too_big), (0, 5000, False))

    def test_a_program_that_cannot_start(self) -> None:
        with self.assertRaises(ParseProblem) as caught:
            parse.run_process([str(Path(tempfile.gettempdir()) / "no-such-program-xyz.exe")], b"", env={}, timeout=5, cap=100)
        self.assertEqual(caught.exception.reason, "start_failed")

    def test_the_child_gets_only_the_environment_it_is_given(self) -> None:
        result = self.run_child("import os; print(sorted(k for k in os.environ if k.upper().startswith('JARVIS')))",
                                env={**os.environ, "JARVIS_X": "1"})
        self.assertIn(b"JARVIS_X", result.stdout)
        result = self.run_child("import os; print('ANTHROPIC_API_KEY' in os.environ)",
                                env={k: v for k, v in os.environ.items() if k.upper() != "ANTHROPIC_API_KEY"})
        self.assertEqual(result.stdout.strip(), b"False")

    def test_the_process_has_no_shell(self) -> None:
        with mock.patch.object(subprocess, "Popen", wraps=subprocess.Popen) as popen:
            self.run_child("pass")
        self.assertFalse(popen.call_args.kwargs.get("shell"))
        self.assertEqual(popen.call_args.kwargs.get("creationflags") & parse.CREATE_NO_WINDOW,
                         parse.CREATE_NO_WINDOW if sys.platform == "win32" else 0)


# --------------------------------------------------------------------------
# The test guard
# --------------------------------------------------------------------------

class GuardTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.dict(os.environ, {GUARD: "1"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_guard_is_on_in_the_tests(self) -> None:
        self.assertEqual(os.environ.get(GUARD), "1")

    def test_the_real_parser_cannot_be_constructed(self) -> None:
        with self.assertRaises(dbk.RealBackendInTests):
            parse.PowerShellParser()
        with self.assertRaises(dbk.RealBackendInTests):
            parse.PowerShellParser(exe="C:\\anything.exe")

    def test_a_fake_process_is_fine_under_the_guard(self) -> None:
        parser = parse.PowerShellParser(runner=serving("basic_get_date"), exe=sys.executable)
        parser.parse("Get-Date")

    def test_powershell_is_never_started_under_the_guard(self) -> None:
        for exe in ("C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe", "powershell.exe", "PWSH.EXE", "pwsh"):
            with mock.patch.object(subprocess, "Popen") as popen:
                with self.assertRaises(dbk.RealBackendInTests):
                    parse.run_process([exe, "-File", "x.ps1"], b"", env={}, timeout=1, cap=10)
            popen.assert_not_called()

    def test_a_parser_built_on_the_real_runner_is_stopped_too(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / "powershell.exe"
            exe.write_bytes(b"x")
            parser = parse.PowerShellParser(runner=parse.run_process, exe=str(exe))
            with mock.patch.object(subprocess, "Popen") as popen:
                with self.assertRaises(dbk.RealBackendInTests):
                    parser.parse("Get-Date")
            popen.assert_not_called()

    def test_the_recorder_refuses_to_run_under_the_guard(self) -> None:
        env = {**os.environ, GUARD: "1"}
        done = subprocess.run([sys.executable, "-B", str(ROOT / "tests" / "record_pc_parse.py")], env=env, cwd=str(ROOT),
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 2)
        self.assertIn("test guard", done.stdout)


# --------------------------------------------------------------------------
# Aliases
# --------------------------------------------------------------------------

class AliasTests(unittest.TestCase):
    def test_the_table_was_recorded_from_a_clean_session(self) -> None:
        self.assertGreaterEqual(len(aliases.ALIASES), 140)
        for alias, target in aliases.ALIASES.items():
            self.assertEqual(alias, alias.lower())
            self.assertTrue(target and " " not in target, target)
        for alias, target in (("rm", "Remove-Item"), ("del", "Remove-Item"), ("erase", "Remove-Item"), ("rd", "Remove-Item"),
                              ("rmdir", "Remove-Item"), ("ri", "Remove-Item"), ("iwr", "Invoke-WebRequest"),
                              ("curl", "Invoke-WebRequest"), ("wget", "Invoke-WebRequest"), ("iex", "Invoke-Expression"),
                              ("sc", "Set-Content"), ("ls", "Get-ChildItem"), ("gci", "Get-ChildItem"), ("%", "ForEach-Object"),
                              ("?", "Where-Object"), ("kill", "Stop-Process"), ("cd", "Set-Location"), ("start", "Start-Process")):
            self.assertEqual(aliases.ALIASES[alias], target, alias)

    def test_the_table_is_data_not_computed(self) -> None:
        source = Path(aliases.__file__).read_text(encoding="utf-8")
        self.assertNotIn("Get-Alias\"", source.split("ALIASES: dict")[1].split("_TARGETS")[0])
        self.assertNotIn("subprocess", source)
        self.assertNotIn("import os", source)

    def test_aliases_resolve(self) -> None:
        for name, canonical in (("rm", "Remove-Item"), ("del", "Remove-Item"), ("ri", "Remove-Item"), ("iwr", "Invoke-WebRequest"),
                                ("sc", "Set-Content"), ("rd", "Remove-Item"), ("ls", "Get-ChildItem"), ("iex", "Invoke-Expression")):
            self.assertEqual(tuple(resolve(name)), (canonical, True, "", ""), name)

    def test_resolution_ignores_case(self) -> None:
        for name in ("RM", "Rm", "rM", "DEL", "Del"):
            self.assertEqual(resolve(name).canonical, "Remove-Item", name)
        self.assertEqual(tuple(resolve("rEmOvE-iTeM")), ("Remove-Item", True, "", ""))
        self.assertEqual(tuple(resolve("REMOVE-ITEM")), ("Remove-Item", True, "", ""))
        self.assertEqual(resolve("IWR").canonical, "Invoke-WebRequest")

    def test_a_module_prefix_is_stripped(self) -> None:
        self.assertEqual(tuple(resolve("Microsoft.PowerShell.Management\\Remove-Item")),
                         ("Remove-Item", True, "", "Microsoft.PowerShell.Management"))
        self.assertEqual(tuple(resolve("microsoft.powershell.utility\\IWR")),
                         ("Invoke-WebRequest", True, "", "microsoft.powershell.utility"))
        self.assertEqual(resolve("Microsoft.PowerShell.Management\\rm").canonical, "Remove-Item")

    def test_a_program_by_full_path(self) -> None:
        got = resolve("C:\\Windows\\System32\\reg.exe")
        self.assertEqual(tuple(got), ("reg", False, "C:\\Windows\\System32", ""))
        self.assertEqual(tuple(resolve("c:\\windows\\system32\\REG.EXE")), ("reg", False, "c:\\windows\\system32", ""))
        self.assertEqual(tuple(resolve("reg.exe")), ("reg", False, "", ""))
        self.assertEqual(tuple(resolve("REG.EXE")), ("reg", False, "", ""))
        self.assertEqual(tuple(resolve("C:/Windows/System32/reg.exe")), ("reg", False, "C:/Windows/System32", ""))
        self.assertEqual(tuple(resolve("\\\\server\\share\\tool.exe")), ("tool", False, "\\\\server\\share", ""))
        self.assertEqual(tuple(resolve(".\\tool.exe")), ("tool", False, ".", ""))

    def test_a_program_is_never_an_alias(self) -> None:
        # PowerShell runs a file called rm.exe, not the alias: the reader must not pretend it is Remove-Item
        self.assertEqual(tuple(resolve("rm.exe")), ("rm", False, "", ""))
        self.assertEqual(tuple(resolve("C:\\tools\\rm")), ("rm", False, "C:\\tools", ""))
        self.assertEqual(tuple(resolve(".\\rm")), ("rm", False, ".", ""))

    def test_a_command_an_alias_stands_for_is_known(self) -> None:
        self.assertEqual(tuple(resolve("Get-ChildItem")), ("Get-ChildItem", True, "", ""))
        self.assertEqual(tuple(resolve("get-childitem")), ("Get-ChildItem", True, "", ""))

    def test_an_unknown_name_comes_back_lower_cased_and_unknown(self) -> None:
        self.assertEqual(tuple(resolve("Foo-Bar")), ("foo-bar", False, "", ""))
        self.assertEqual(tuple(resolve("git")), ("git", False, "", ""))
        self.assertEqual(tuple(resolve("")), ("", False, "", ""))

    def test_look_alike_characters_are_not_folded(self) -> None:
        self.assertEqual(resolve("Rem\u043eve-Item").known, False)          # Cyrillic o
        self.assertEqual(resolve("\u212aill").known, False)                  # Kelvin sign is not a K
        self.assertEqual(resolve("Remove\uff0dItem").known, False)           # full-width hyphen
        self.assertEqual(resolve("r\u0131").known, False)                    # dotless i

    def test_ascii_lower_only_touches_ascii(self) -> None:
        self.assertEqual(aliases.ascii_lower("ABC-\u00c9\u212a"), "abc-\u00c9\u212a")

    def test_resolution_is_the_policys_view_of_a_parsed_command(self) -> None:
        for fixture, canonical in (("alias_rm", "Remove-Item"), ("alias_del", "Remove-Item"), ("mixed_case_name", "Remove-Item"),
                                   ("module_prefix", "Remove-Item"), ("backtick_in_name", "Remove-Item"),
                                   ("iex_alias", "Invoke-Expression"), ("download_stand_in", "Invoke-WebRequest"),
                                   ("amp_single_quoted_name", "get-date"), ("reg_full_path", "reg"), ("reg_bare_exe", "reg")):
            with self.subTest(fixture):
                self.assertEqual(resolve(cmd(fixture).name_value).canonical, canonical)


if __name__ == "__main__":
    unittest.main()
