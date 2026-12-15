"""Full PC access for a Jarvis job (PLAN-full-access.md). Built so far (part 1):

* ``parse``: reads one PowerShell command with PowerShell's own parser and describes it as a tree (``Parsed``) - it never
  runs it. Anything the reader cannot describe shows as an ``Other`` node (kind "other" or "unknown"), never dropped.
* ``aliases``: the fixed table of PowerShell's own aliases and ``resolve(name)``.

Deciding what a parsed command may do (the limits, the policy) is a later part and lives elsewhere.
"""
