"""Records tests/fixtures/pc_bypass_parse.json.gz (gzip, mtime 0): the real pc_parse.ps1 (PowerShell's parser; it never runs a command) over every
command of tests/fixtures/pc_bypass.txt and the wrapped variants of the refused ones. Run it by hand, once, whenever the
commands or the script change:

    "$LOCALAPPDATA/Programs/Python/Python313/python.exe" -B tests/record_pc_bypass.py

The test guard (JARVIS_DESKTOP_TEST_GUARD) must be unset: this starts the real powershell.exe. Run it as a script, not through the
tests package (importing that sets the guard). A command the reader refuses before starting anything (a hidden character, too long)
is recorded with its reason. Nothing is written when an answer does not load strictly.
"""

from __future__ import annotations

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from briefing_reader.pcjob import parse  # noqa: E402
from pc_bypass_corpus import all_commands, read_parse_data, sha, write_parse_data  # noqa: E402


def record_one(parser: parse.PowerShellParser, command: str) -> dict[str, object]:
    try:
        text = parser.raw(command)
        parse.load(text)
    except parse.ParseProblem as problem:
        if problem.reason in ("too_long", "nul", "bad_text", "control", "hidden", "loads_code", "not_text"):
            return {"sha256": sha(command), "problem": problem.reason}
        raise
    return {"sha256": sha(command), "json": json.loads(text)}


def main() -> int:
    if os.environ.get("JARVIS_DESKTOP_TEST_GUARD", "") == "1":
        print("the test guard is on: unset JARVIS_DESKTOP_TEST_GUARD to record")
        return 2
    parser = parse.PowerShellParser()
    commands = all_commands()
    names = list(commands)
    entries: dict[str, dict[str, object]] = {}
    old = _old_entries()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda name: (name, old.get(sha(commands[name])) or _try(parser, commands[name])), names))
    for name, result in results:
        if isinstance(result, str):
            print(f"{name}: {result}")
            return 1
        entries[name] = result
    lines = [f"{json.dumps(name)}: {json.dumps(entry, separators=(',', ':'), ensure_ascii=True)}" for name, entry in entries.items()]
    body = '{\n"script_sha256": ' + json.dumps(parse.SCRIPT_SHA256) + ',\n"entries": {\n' + ",\n".join(lines) + "\n}\n}\n"
    write_parse_data(body)
    print(f"recorded {len(entries)} commands, {len(body)} bytes before gzip")
    return 0


def _old_entries() -> dict[str, dict[str, object]]:
    """What an earlier run recorded, by the command's sha256 (a command that did not change is not parsed again), provided it was
    recorded with the script as it is now."""
    try:
        data = read_parse_data()
    except (OSError, ValueError):
        return {}
    if data.get("script_sha256") != parse.SCRIPT_SHA256:
        return {}
    return {entry["sha256"]: entry for entry in data["entries"].values()}


def _try(parser: parse.PowerShellParser, command: str):
    try:
        return record_one(parser, command)
    except parse.ParseProblem as problem:
        return problem.reason


if __name__ == "__main__":
    sys.exit(main())
