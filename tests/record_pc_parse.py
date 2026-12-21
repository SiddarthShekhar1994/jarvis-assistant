"""Records tests/fixtures/pc_parse.json: the real pc_parse.ps1 (PowerShell's parser; it never runs a command) over every
command of tests/fixtures/pc_commands.txt. Run it by hand, once, whenever the commands or the script change:

    "$LOCALAPPDATA/Programs/Python/Python313/python.exe" -B tests/record_pc_parse.py

The test guard (JARVIS_DESKTOP_TEST_GUARD) must be unset: this starts the real powershell.exe. Run it as a script, not
through the tests package (importing that sets the guard). It checks every answer loads strictly and writes nothing if
one does not. The file holds one entry per command: the command's sha256 (so a changed command is noticed) and the
script's answer; and the script's own sha256 (parse.SCRIPT_SHA256) it was recorded with.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from briefing_reader.pcjob import parse  # noqa: E402
from pc_fixture_commands import PARSE_FILE, command_sha256, read_commands  # noqa: E402


def main() -> int:
    if os.environ.get("JARVIS_DESKTOP_TEST_GUARD", "") == "1":
        print("the test guard is on: unset JARVIS_DESKTOP_TEST_GUARD to record")
        return 2
    parser = parse.PowerShellParser()
    entries: dict[str, dict[str, object]] = {}
    for name, command in read_commands().items():
        try:
            text = parser.raw(command)
            parse.load(text)
        except parse.ParseProblem as problem:
            print(f"{name}: {problem.reason}")
            return 1
        entries[name] = {"sha256": command_sha256(command), "json": json.loads(text)}
    lines = [f"{json.dumps(name)}: {json.dumps(entry, separators=(',', ':'), ensure_ascii=True)}" for name, entry in entries.items()]
    body = '{\n"script_sha256": ' + json.dumps(parse.SCRIPT_SHA256) + ',\n"entries": {\n' + ",\n".join(lines) + "\n}\n}\n"
    PARSE_FILE.write_text(body, encoding="ascii", newline="\n")
    print(f"recorded {len(entries)} commands, {len(body)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
