"""traces.py: one row per run, codes and numbers only, kept 30 days (quick fixes 2026-12-06)."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from briefing_reader import traces
from briefing_reader.ask import planner


class TracesTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        traces.configure(self.data)
        self.addCleanup(traces.configure, None)

    def rows(self) -> list[dict]:
        return traces.read(self.data / traces.FOLDER)

    def test_nothing_is_written_until_configured(self) -> None:
        traces.configure(None)
        self.assertFalse(traces.record("ask", "planner:main", ms=1200))
        self.assertFalse((self.data / traces.FOLDER).exists())

    def test_a_row_holds_codes_and_numbers_only(self) -> None:
        self.assertTrue(traces.record("ask", "planner:main", ms=1234.6, turns=3,
                                      tools=["WebSearch", "mcp__jarvis__calendar", "WebSearch"],
                                      tokens_in=900, tokens_out=120, result="ok"))
        self.assertTrue(traces.record("agent", "task", ms=5000, tools=7, result="failed", error="guard:tool_use"))
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        ask, agent = rows
        self.assertEqual(set(ask), {"at", "kind", "what", "ms", "turns", "tools", "tokens_in", "tokens_out", "result",
                                    "error"})
        self.assertEqual((ask["kind"], ask["what"], ask["ms"], ask["turns"], ask["tools"], ask["result"],
                          ask["error"]),
                         ("ask", "planner:main", 1234, 3, ["WebSearch", "mcp__jarvis__calendar"], "ok", ""))
        self.assertEqual((agent["tools"], agent["error"]), (7, "guard:tool_use"))
        self.assertRegex(ask["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")

    def test_text_never_gets_in(self) -> None:
        said = "Email Ana Lopez at ana@example.com about the budget"
        traces.record("ask", said, result=said, error=said, tools=[said])
        raw = (self.data / traces.FOLDER).glob("traces-*.jsonl").__next__().read_text(encoding="utf-8")
        for word in ("Ana Lopez", "ana@example.com", "about the budget", " "):
            self.assertNotIn(word, raw.replace(", ", ","))
        row = self.rows()[0]
        self.assertLessEqual(len(row["what"]), 40)
        self.assertFalse(traces.record("mail", "x"))                   # an unknown kind is refused

    def test_old_files_are_pruned_after_30_days_once_per_process(self) -> None:
        folder = self.data / traces.FOLDER
        folder.mkdir()
        old, recent = folder / "traces-2026-10-01.jsonl", folder / "traces-2026-11-20.jsonl"
        for path, days in ((old, 31), (recent, 16)):
            path.write_text("{}\n", encoding="utf-8")
            when = time.time() - days * 86400
            os.utime(path, (when, when))
        traces.record("standing", "radar", ms=10)
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())

    def test_many_writers_at_once_lose_nothing(self) -> None:
        def write(n: int) -> None:
            for i in range(100):
                traces.record("standing", f"w{n}", turns=i)

        threads = [threading.Thread(target=write, args=(n,)) for n in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        rows = self.rows()
        self.assertEqual(len(rows), 400)
        self.assertEqual({(row["what"], row["turns"]) for row in rows},
                         {(f"w{n}", i) for n in range(4) for i in range(100)})

    def test_the_planner_writes_its_run_row(self) -> None:
        result = SimpleNamespace(init=SimpleNamespace(tools=("WebSearch",)), outcome="timeout",
                                 failure=SimpleNamespace(kind="timeout"),
                                 stats=SimpleNamespace(duration_ms=61000, turns=2, input_tokens=10, output_tokens=0))
        planner._trace(result, "planner:desktop")
        row = self.rows()[0]
        self.assertEqual((row["kind"], row["what"], row["ms"], row["result"], row["error"], row["tools"]),
                         ("ask", "planner:desktop", 61000, "timeout", "timeout", ["WebSearch"]))
        json.dumps(row)


if __name__ == "__main__":
    unittest.main()
