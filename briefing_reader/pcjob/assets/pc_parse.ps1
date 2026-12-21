# pc_parse.ps1 - reads one PowerShell command and describes it as JSON. It only PARSES: no part of the command is ever
# run, expanded, evaluated or looked up (the parser's tree is walked, nothing in it is asked for its value or its command).
#
#   stdin   one line: the command as base64 of its UTF-8 bytes (no code page trouble)
#   stdout  one JSON object, ASCII only (every other character is a \uXXXX escape)
#
# Shape (briefing_reader/pcjob/parse.py loads it strictly):
#   {"v":1,"incomplete":bool,"error_count":n,"errors":["ErrorId",...],
#    "tokens":{"count":n,"stop_parsing":n,"here_strings":n,"backtick_newlines":n,"comments":[{"text":s,"block":bool}]},
#    "script":<script_block node>}
#   or {"v":1,"fatal":"<what failed>"}
# Every AST type is either described below or shown as {"kind":"other"|"unknown","ast":"<type name>","text":...}:
# "other" is a type this script knows by name but does not describe, "unknown" is one it has never heard of (or one
# nested too deep). Nothing is dropped. This file is pinned by a sha256 in parse.py: ASCII only, LF line ends.

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$script:MaxDepth = 48
$script:KnownAst = @(
    'ArrayExpressionAst', 'ArrayLiteralAst', 'AssignmentStatementAst', 'AttributeAst', 'AttributedExpressionAst',
    'BaseCtorInvokeMemberExpressionAst', 'BinaryExpressionAst', 'BlockStatementAst', 'BreakStatementAst',
    'CatchClauseAst', 'CommandAst', 'CommandExpressionAst', 'CommandParameterAst', 'ConfigurationDefinitionAst',
    'ConstantExpressionAst', 'ContinueStatementAst', 'ConvertExpressionAst', 'DataStatementAst', 'DoUntilStatementAst',
    'DoWhileStatementAst', 'DynamicKeywordStatementAst', 'ErrorExpressionAst', 'ErrorStatementAst', 'ExitStatementAst',
    'ExpandableStringExpressionAst', 'FileRedirectionAst', 'ForEachStatementAst', 'ForStatementAst',
    'FunctionDefinitionAst', 'FunctionMemberAst', 'HashtableAst', 'IfStatementAst', 'IndexExpressionAst',
    'InvokeMemberExpressionAst', 'MemberExpressionAst', 'MergingRedirectionAst', 'NamedAttributeArgumentAst',
    'NamedBlockAst', 'ParamBlockAst', 'ParameterAst', 'ParenExpressionAst', 'PipelineAst', 'PropertyMemberAst',
    'ReturnStatementAst', 'ScriptBlockAst', 'ScriptBlockExpressionAst', 'StatementBlockAst', 'StringConstantExpressionAst',
    'SubExpressionAst', 'SwitchStatementAst', 'ThrowStatementAst', 'TrapStatementAst', 'TryStatementAst',
    'TypeConstraintAst', 'TypeDefinitionAst', 'TypeExpressionAst', 'UnaryExpressionAst', 'UsingExpressionAst',
    'UsingStatementAst', 'VariableExpressionAst', 'WhileStatementAst')

# ---------------------------------------------------------------- JSON out (ours: no depth limit, ASCII only)

function Add-JsonString([string]$s, [System.Text.StringBuilder]$sb) {
    [void]$sb.Append('"')
    foreach ($ch in $s.ToCharArray()) {
        $code = [int]$ch
        if ($ch -ceq '"') { [void]$sb.Append('\"') }
        elseif ($ch -ceq '\') { [void]$sb.Append('\\') }
        elseif ($code -ge 32 -and $code -le 126) { [void]$sb.Append($ch) }
        else { [void]$sb.Append('\u').Append($code.ToString('x4')) }
    }
    [void]$sb.Append('"')
}

function Add-Json($v, [System.Text.StringBuilder]$sb) {
    if ($null -eq $v) { [void]$sb.Append('null') }
    elseif ($v -is [string]) { Add-JsonString $v $sb }
    elseif ($v -is [bool]) { if ($v) { [void]$sb.Append('true') } else { [void]$sb.Append('false') } }
    elseif ($v -is [int]) { [void]$sb.Append($v.ToString([System.Globalization.CultureInfo]::InvariantCulture)) }
    elseif ($v -is [System.Collections.IDictionary]) {
        [void]$sb.Append('{')
        $first = $true
        foreach ($key in $v.Keys) {
            if (-not $first) { [void]$sb.Append(',') }
            $first = $false
            Add-JsonString ([string]$key) $sb
            [void]$sb.Append(':')
            Add-Json $v[$key] $sb
        }
        [void]$sb.Append('}')
    }
    elseif ($v -is [System.Collections.IList]) {
        [void]$sb.Append('[')
        $first = $true
        foreach ($item in $v) {
            if (-not $first) { [void]$sb.Append(',') }
            $first = $false
            Add-Json $item $sb
        }
        [void]$sb.Append(']')
    }
    else { throw 'json_type' }
}

# ---------------------------------------------------------------- the tree

function New-Other([string]$kind, [string]$type, $ast) {
    [ordered]@{ kind = $kind; ast = $type; text = $ast.Extent.Text }
}

function Get-List($items, [int]$d) {
    $list = New-Object 'System.Collections.Generic.List[object]'
    if ($null -ne $items) { foreach ($item in $items) { [void]$list.Add((Get-Node $item $d)) } }
    , $list
}

# The statements of a block (and its traps, which are statements too) as a list of nodes.
function Get-Statements($statements, $traps, [int]$d) {
    $list = New-Object 'System.Collections.Generic.List[object]'
    if ($null -ne $statements) { foreach ($s in $statements) { [void]$list.Add((Get-Node $s $d)) } }
    if ($null -ne $traps) { foreach ($t in $traps) { [void]$list.Add((Get-Node $t $d)) } }
    , $list
}

function Get-ScriptBlock($ast, [int]$d) {
    $blocks = New-Object 'System.Collections.Generic.List[object]'
    foreach ($b in @($ast.DynamicParamBlock, $ast.BeginBlock, $ast.ProcessBlock, $ast.EndBlock)) {
        if ($null -ne $b) {
            [void]$blocks.Add([ordered]@{
                name = ([string]$b.BlockKind).ToLowerInvariant()
                unnamed = [bool]$b.Unnamed
                statements = (Get-Statements $b.Statements $b.Traps $d) })
        }
    }
    $extras = New-Object 'System.Collections.Generic.List[object]'
    if ($null -ne $ast.ParamBlock) { [void]$extras.Add((Get-Node $ast.ParamBlock $d)) }
    if ($null -ne $ast.Attributes) { foreach ($a in $ast.Attributes) { [void]$extras.Add((Get-Node $a $d)) } }
    if ($null -ne $ast.UsingStatements) { foreach ($u in $ast.UsingStatements) { [void]$extras.Add((Get-Node $u $d)) } }
    [ordered]@{ kind = 'script_block'; text = $ast.Extent.Text; blocks = $blocks; extras = $extras
                requires = ($null -ne $ast.ScriptRequirements) }
}

function Get-StreamName($stream) { [string]$stream }

function Get-Redirection($ast, [int]$d) {
    $prefix = @{ Output = ''; Error = '2'; Warning = '3'; Verbose = '4'; Debug = '5'; Information = '6'; All = '*' }
    $from = [string]$ast.FromStream
    if ($ast.GetType().Name -ceq 'FileRedirectionAst') {
        $op = $prefix[$from] + $(if ($ast.Append) { '>>' } else { '>' })
        return [ordered]@{ kind = 'redirection'; form = 'file'; stream = $from; to_stream = $null; append = [bool]$ast.Append
                           operator = $op; target = (Get-Node $ast.Location $d); text = $ast.Extent.Text }
    }
    $to = [string]$ast.ToStream
    $toNumber = @{ Output = '1'; Error = '2'; Warning = '3'; Verbose = '4'; Debug = '5'; Information = '6'; All = '*' }
    [ordered]@{ kind = 'redirection'; form = 'merge'; stream = $from; to_stream = $to; append = $false
                operator = ($prefix[$from] + '>&' + $toNumber[$to]); target = $null; text = $ast.Extent.Text }
}

function Get-Redirections($ast, [int]$d) {
    $list = New-Object 'System.Collections.Generic.List[object]'
    foreach ($r in $ast.Redirections) {
        $rtype = $r.GetType().Name
        if ($rtype -ceq 'FileRedirectionAst' -or $rtype -ceq 'MergingRedirectionAst') { [void]$list.Add((Get-Redirection $r $d)) }
        else { [void]$list.Add((New-Other 'unknown' $rtype $r)) }
    }
    , $list
}

function Get-StringType($t) {
    switch -CaseSensitive ([string]$t) {
        'BareWord' { 'bareword' }
        'SingleQuoted' { 'single' }
        'DoubleQuoted' { 'double' }
        'SingleQuotedHereString' { 'here_single' }
        'DoubleQuotedHereString' { 'here_double' }
        default { 'other:' + [string]$t }
    }
}

function Get-Node($ast, [int]$d) {
    $type = $ast.GetType().Name
    if ($d -gt $script:MaxDepth) { return (New-Other 'unknown' $type $ast) }
    $e = $d + 1
    $text = $ast.Extent.Text
    switch -CaseSensitive ($type) {
        'ScriptBlockAst' { return (Get-ScriptBlock $ast $e) }
        'ScriptBlockExpressionAst' { return (Get-ScriptBlock $ast.ScriptBlock $e) }
        'PipelineAst' {
            $bg = $false
            $prop = $ast.PSObject.Properties['Background']
            if ($null -ne $prop) { $bg = [bool]$prop.Value }
            return [ordered]@{ kind = 'pipeline'; text = $text; background = $bg; elements = (Get-List $ast.PipelineElements $e) }
        }
        'CommandAst' {
            $elements = New-Object 'System.Collections.Generic.List[object]'
            $name = $null
            $stop = $false
            $i = 0
            foreach ($el in $ast.CommandElements) {
                $node = Get-Node $el $e
                if ($i -eq 0) { $name = $node }
                else {
                    [void]$elements.Add($node)
                    if ($node['kind'] -ceq 'string' -and $node['string_type'] -ceq 'bareword' -and $node['text'] -ceq '--%') { $stop = $true }
                }
                $i++
            }
            $invocation = switch -CaseSensitive ([string]$ast.InvocationOperator) {
                'Unknown' { 'none' } 'Ampersand' { '&' } 'Dot' { '.' } default { 'other:' + [string]$ast.InvocationOperator }
            }
            $nameText = ''
            $nameConstant = $false
            if ($null -ne $name) { $nameText = $name['text']; $nameConstant = ($name['kind'] -ceq 'string') }
            return [ordered]@{ kind = 'command'; text = $text; invocation = $invocation; name_text = $nameText
                               name_constant = $nameConstant; name = $name; elements = $elements
                               redirections = (Get-Redirections $ast $e); stop_parsing = $stop
                               defining_keyword = ($null -ne $ast.DefiningKeyword) }
        }
        'CommandExpressionAst' {
            return [ordered]@{ kind = 'expression'; text = $text; expression = (Get-Node $ast.Expression $e)
                               redirections = (Get-Redirections $ast $e) }
        }
        'CommandParameterAst' {
            $arg = $null
            if ($null -ne $ast.Argument) { $arg = Get-Node $ast.Argument $e }
            $dash = ''
            if ($text.Length -gt 0) { $dash = $text.Substring(0, 1) }
            return [ordered]@{ kind = 'parameter'; text = $text; name = $ast.ParameterName; dash = $dash; argument = $arg }
        }
        'StringConstantExpressionAst' {
            return [ordered]@{ kind = 'string'; text = $text; string_type = (Get-StringType $ast.StringConstantType); value = $ast.Value }
        }
        'ConstantExpressionAst' {
            return [ordered]@{ kind = 'number'; text = $text; number_type = $ast.StaticType.Name; value = [string]$ast.Value }
        }
        'ExpandableStringExpressionAst' {
            return [ordered]@{ kind = 'expandable'; text = $text; string_type = (Get-StringType $ast.StringConstantType)
                               raw = $ast.Value; parts = (Get-List $ast.NestedExpressions $e) }
        }
        'VariableExpressionAst' {
            $kind = 'variable'
            if ($ast.Splatted) { $kind = 'splat' }
            return [ordered]@{ kind = $kind; text = $text; name = $ast.VariablePath.UserPath; drive = $ast.VariablePath.DriveName }
        }
        'ArrayLiteralAst' { return [ordered]@{ kind = 'array'; text = $text; items = (Get-List $ast.Elements $e) } }
        'ArrayExpressionAst' {
            return [ordered]@{ kind = 'array_expr'; text = $text
                               statements = (Get-Statements $ast.SubExpression.Statements $ast.SubExpression.Traps $e) }
        }
        'SubExpressionAst' {
            return [ordered]@{ kind = 'subexpr'; text = $text
                               statements = (Get-Statements $ast.SubExpression.Statements $ast.SubExpression.Traps $e) }
        }
        'ParenExpressionAst' { return [ordered]@{ kind = 'paren'; text = $text; pipeline = (Get-Node $ast.Pipeline $e) } }
        'HashtableAst' {
            $pairs = New-Object 'System.Collections.Generic.List[object]'
            foreach ($pair in $ast.KeyValuePairs) {
                [void]$pairs.Add([ordered]@{ key = (Get-Node $pair.Item1 $e); value = (Get-Node $pair.Item2 $e) })
            }
            return [ordered]@{ kind = 'hashtable'; text = $text; pairs = $pairs }
        }
        'InvokeMemberExpressionAst' {
            return [ordered]@{ kind = 'method_call'; text = $text; target = (Get-Node $ast.Expression $e)
                               member = (Get-Node $ast.Member $e); static = [bool]$ast.Static
                               arguments = (Get-List $ast.Arguments $e) }
        }
        'MemberExpressionAst' {
            return [ordered]@{ kind = 'member'; text = $text; target = (Get-Node $ast.Expression $e)
                               member = (Get-Node $ast.Member $e); static = [bool]$ast.Static }
        }
        'TypeExpressionAst' { return [ordered]@{ kind = 'type_literal'; text = $text; type = $ast.TypeName.FullName } }
        'ConvertExpressionAst' {
            return [ordered]@{ kind = 'convert'; text = $text; type = $ast.Type.TypeName.FullName; child = (Get-Node $ast.Child $e) }
        }
        'IndexExpressionAst' {
            return [ordered]@{ kind = 'index'; text = $text; target = (Get-Node $ast.Target $e); index = (Get-Node $ast.Index $e) }
        }
        'UnaryExpressionAst' {
            return [ordered]@{ kind = 'unary'; text = $text; operator = [string]$ast.TokenKind; child = (Get-Node $ast.Child $e) }
        }
        'BinaryExpressionAst' {
            return [ordered]@{ kind = 'binary'; text = $text; operator = [string]$ast.Operator
                               left = (Get-Node $ast.Left $e); right = (Get-Node $ast.Right $e) }
        }
        default {
            $kind = 'unknown'
            if ($script:KnownAst -ccontains $type) { $kind = 'other' }
            return (New-Other $kind $type $ast)
        }
    }
}

# ---------------------------------------------------------------- tokens: what the tree cannot show

function Get-TokenFacts($tokens, [string]$source) {
    $stop = 0; $here = 0; $ticks = 0
    $comments = New-Object 'System.Collections.Generic.List[object]'
    $continuation = '`(\r\n|\n|\r)'
    $prevEnd = 0
    foreach ($t in $tokens) {
        $start = [Math]::Min($t.Extent.StartOffset, $source.Length)   # the end-of-input token starts one past the text
        if ($start -gt $prevEnd) { $ticks += [regex]::Matches($source.Substring($prevEnd, $start - $prevEnd), $continuation).Count }
        if ($t.Extent.EndOffset -gt $prevEnd) { $prevEnd = [Math]::Min($t.Extent.EndOffset, $source.Length) }
        $kind = [string]$t.Kind
        if ($kind -ceq 'Comment') {
            [void]$comments.Add([ordered]@{ text = $t.Text; block = $t.Text.StartsWith('<#') })
            continue
        }
        if ($kind -ceq 'HereStringLiteral' -or $kind -ceq 'HereStringExpandable') { $here++ }
        if ($kind -ceq 'Generic' -and $t.Text -ceq '--%') { $stop++ }
        if ($kind -cne 'StringLiteral' -and $kind -cne 'HereStringLiteral') {
            $ticks += [regex]::Matches($t.Text, $continuation).Count
        }
    }
    [ordered]@{ count = @($tokens).Count; stop_parsing = $stop; here_strings = $here; backtick_newlines = $ticks; comments = $comments }
}

# ---------------------------------------------------------------- main

function Write-Out([string]$json) {
    [Console]::Out.Write($json)
    [Console]::Out.Flush()
}

try {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line -or $line.Length -gt 40000) { throw 'bad_input' }   # an empty line is the empty command
    $strict = New-Object System.Text.UTF8Encoding($false, $true)
    $source = $strict.GetString([Convert]::FromBase64String($line.Trim()))

    $tokens = $null
    $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseInput($source, [ref]$tokens, [ref]$errors)

    $ids = New-Object 'System.Collections.Generic.List[object]'
    $incomplete = $false
    foreach ($err in $errors) {
        [void]$ids.Add([string]$err.ErrorId)
        if ($err.IncompleteInput) { $incomplete = $true }
    }
    $result = [ordered]@{
        v = 1
        incomplete = $incomplete
        error_count = $ids.Count
        errors = $ids
        tokens = (Get-TokenFacts $tokens $source)
        script = (Get-Node $ast 0)
    }
    $sb = New-Object System.Text.StringBuilder
    Add-Json $result $sb
    Write-Out $sb.ToString()
    exit 0
}
catch {
    $fatal = [ordered]@{ v = 1; fatal = ($_.Exception.GetType().Name + ': ' + [string]$_.FullyQualifiedErrorId) }
    $sb = New-Object System.Text.StringBuilder
    Add-Json $fatal $sb
    Write-Out $sb.ToString()
    exit 2
}
