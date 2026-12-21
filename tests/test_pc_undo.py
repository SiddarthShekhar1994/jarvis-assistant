"""briefing_reader.pcjob.undo and undo_win (PLAN-full-access section 5, BRIEF pc-6): before a command the owner allowed runs, Jarvis saves
what it will change; one click later it puts that back, also after a restart. Every undo shape is shown there and back byte for byte;
every refusal; a crash between "doing" and "done"; a full disk; a value changed since; a journal line changed on disk; a file swapped
for a link while the card waits.

The PC is made up: the registry is ``FakeRegistry`` (nothing here ever writes the real registry), the disk is ``PretendFiles`` over a
temporary folder (the real file code of undo_win runs there), the Recycle Bin is tests.desktop_fakes.FakeRecycleBin, the policy's own
view of this PC is tests/pc_bypass_corpus.py's. Real decisions come from ``policy.decide`` on recorded parses: no PowerShell is
started and no command is ever run."""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pc_bypass_corpus as corpus  # noqa: E402
from desktop_fakes import FakeDesktopBackend, FakeRecycleBin  # noqa: E402
from pc_undo_fakes import FakeRegistry, PretendFiles  # noqa: E402
from briefing_reader.desktop import fileops as fo  # noqa: E402
from briefing_reader.desktop import journal as dj  # noqa: E402
from briefing_reader.desktop import recycle  # noqa: E402
from briefing_reader.desktop.backend import RealBackendInTests  # noqa: E402
from briefing_reader.pcjob import decision as dec  # noqa: E402
from briefing_reader.pcjob import journal as pj  # noqa: E402
from briefing_reader.pcjob import look, policy, undo, undo_win  # noqa: E402
from briefing_reader.pcjob.undo import (ASK, REFUSED, UNDONE, Before, FileRefused, Outcome, PcUndo, RegData,  # noqa: E402
                                        RegistryRefused)

DATA = corpus.read_parse_data()
ROWS = {row.id: row for row in corpus.read_bypass()}
ME = "C:\\Users\\me"
DOCS = ME + "\\Documents"
NOTES = ME + "\\notes.txt"
KEY = "HKCU\\Software\\Test"
PARTS = ("Software", "Test")
SECRET = "sk-ant-api03-" + "Z" * 24                          # shaped like a key, made up
SENTINEL = "SENTINEL-VALUE-1234"

VALUES = [("string", "hello"), ("string", ""), ("expand_string", "%TEMP%\\x"), ("multi_string", ["a", "", "b"]),
          ("multi_string", []), ("dword", 0), ("dword", 0xFFFFFFFF), ("qword", 1 << 63), ("qword", (1 << 64) - 1),
          ("binary", bytes(range(256))), ("binary", b""), ("none", b"\x01\x02"), ("none", b"")]


def card(shape: str, targets: tuple[str, ...], what: str = "") -> dec.Decision:
    return dec.Decision(verdict=dec.CARD, kind=dec.K_CARD, undo_shape=shape, targets=tuple(targets), what=what)


def hold_places(ctx: Any, gate: threading.Event) -> None:
    """Every bounded place of ``ctx`` taken by a worker that waits for ``gate``."""
    def hold() -> None:
        try:
            ctx.run(lambda: gate.wait(10))
        except undo.TimedOut:
            pass

    for _ in range(undo.MAX_BUSY):
        threading.Thread(target=hold, daemon=True).start()


def real_decision(row_id: str) -> dec.Decision:
    job = policy.PolicyJob(parser=corpus.RecordedParser(DATA["entries"]), environ=corpus.ENVIRON, jarvis_dirs=corpus.JARVIS_DIRS,
                           folder=corpus.JOB_FOLDER, disk=corpus.FakeDisk())
    return policy.decide("PowerShell", {"command": ROWS[row_id].command}, job)


class UndoCase(unittest.TestCase):
    """A made-up PC, a journal in a temporary folder and an Undo over them."""

    limit_s = 8.0

    def setUp(self) -> None:
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix="pc-undo-")))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.fake = FakeDesktopBackend(self.root / "disk")
        for folder in (ME, DOCS, DOCS + "\\Stuff", ME + "\\Backup", ME + "\\Downloads"):
            self.fake.make_dir(folder)
        self.registry = FakeRegistry()
        self.files = PretendFiles(self.fake)
        self.bin = FakeRecycleBin(self.fake)
        self.journal_root = self.root / "journal"
        self.journal = pj.PcJournal(self.journal_root, "job1")
        self.job = policy.PolicyJob(parser=None, environ=corpus.ENVIRON, jarvis_dirs=corpus.JARVIS_DIRS, folder=corpus.JOB_FOLDER,
                                    disk=corpus.FakeDisk())  # type: ignore[arg-type]
        self.undo = self.make_undo()
        self.addCleanup(self.files.gate.set)
        self.addCleanup(self.registry.gate.set)

    def make_undo(self, **options: Any) -> PcUndo:
        options.setdefault("limit_s", self.limit_s)
        return PcUndo(pj.PcJournal(self.journal_root, "job1"), self.job, self.files, self.registry, self.bin, **options)

    # ---- the made-up PC ------------------------------------------------------------------------------------------

    def put(self, path: str, data: bytes = b"x") -> str:
        return self.fake.make_file(path, data)

    def folder(self, path: str) -> str:
        return self.fake.make_dir(path)

    def read(self, path: str) -> bytes:
        return Path(self.fake.real(path)).read_bytes()

    def there(self, path: str) -> bool:
        return os.path.lexists(self.fake.real(path))

    def tmp_files(self, folder: str) -> list[str]:
        return [name for name in os.listdir(self.fake.real(folder)) if name.endswith(".jarvis-tmp")]

    def yes(self, seq: int, undo: PcUndo | None = None) -> Outcome:
        """The owner clicks Undo and says yes to what he is shown: the ASK's own token goes back (what is not an ASK stands)."""
        undo = undo or self.undo
        asked = undo.undo(seq)
        return undo.undo(seq, asked.token) if asked.kind == ASK else asked

    # ---- one step the way the runner will do it -------------------------------------------------------------------

    def step(self, seq: int, decision: dec.Decision, command: Any = None, *, ok: bool = True,
             undo: PcUndo | None = None) -> Before:
        undo = undo or self.undo
        before = undo.prepare(decision)
        self.assertIsNotNone(before, "the step could not be saved")
        assert before is not None
        undo.begin(seq, before)                         # on disk before the command may run
        if command is not None:
            command()
        undo.end(seq, before, ok, undo.settle(before))
        return before

    def tamper(self, seq: int, **fields: Any) -> None:
        """What a journal line may become on disk: the first "doing" line of step ``seq`` with other facts."""
        lines = self.journal.path.read_text("ascii").splitlines()
        out = []
        for line in lines:
            value = json.loads(line)
            if value["seq"] == seq and value["state"] == "doing" and not value["undo"]:
                value["data"].update(fields)
            out.append(json.dumps(value, separators=(",", ":")))
        self.journal.path.write_text("\n".join(out) + "\n", "ascii")

    def state(self, seq: int) -> str:
        return pj.PcJournal(self.journal_root, "job1").items()[seq].state


# ==========================================================================================================================
# The registry
# ==========================================================================================================================

class RegistryTests(UndoCase):
    def target(self, name: str = "Flag") -> tuple[str, ...]:
        return (f"{KEY}::{name}",)

    def set_step(self, seq: int, name: str, new: RegData, *, shape: str = dec.U_REGISTRY_SET) -> Before:
        return self.step(seq, card(shape, self.target(name)), lambda: self.registry.put(PARTS, name, new.kind, new.data))

    def test_every_type_goes_there_and_back_exactly(self) -> None:
        for number, (kind, data) in enumerate(VALUES, 1):
            with self.subTest(kind=kind, data=data):
                name = f"V{number}"
                self.registry.put(PARTS, name, kind, data)
                self.set_step(number, name, RegData("string", "changed"))
                self.assertEqual(self.registry.get(PARTS, name), RegData("string", "changed"))
                self.assertEqual(self.undo.undo(number), Outcome(UNDONE))
                got = self.registry.get(PARTS, name)
                assert got is not None
                self.assertEqual((got.kind, got.data), (kind, data))
                self.assertEqual(type(got.data), type(data))
                self.assertEqual(self.state(number), "undone")

    def test_a_value_that_is_removed_comes_back_with_its_type(self) -> None:
        for number, (kind, data) in enumerate(VALUES, 1):
            with self.subTest(kind=kind):
                name = f"R{number}"
                self.registry.put(PARTS, name, kind, data)
                self.step(number, card(dec.U_REGISTRY_REMOVE, self.target(name)),
                          lambda name=name: self.registry.values.pop((undo_key(PARTS), name.casefold())))
                self.assertIsNone(self.registry.get(PARTS, name))
                self.assertEqual(self.undo.undo(number), Outcome(UNDONE))
                got = self.registry.get(PARTS, name)
                assert got is not None
                self.assertEqual((got.kind, got.data), (kind, data))

    def test_a_value_that_was_not_there_is_removed_again_and_its_key_stays(self) -> None:
        self.registry.add_key(*PARTS)
        before = self.set_step(1, "Flag", RegData("dword", 1))
        self.assertFalse(before.data["there"])
        self.assertTrue(before.data["key_there"])
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertIsNone(self.registry.get(PARTS, "Flag"))
        self.assertTrue(self.registry.key_exists(PARTS))

    def test_when_even_the_key_was_not_there_an_empty_key_is_left_and_it_is_said(self) -> None:
        before = self.set_step(1, "Flag", RegData("dword", 1))
        self.assertFalse(before.data["key_there"])
        self.assertIn("empty key stays", self.undo.line(before))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_KEY_STAYS))
        self.assertIsNone(self.registry.get(PARTS, "Flag"))
        self.assertTrue(self.registry.key_exists(PARTS))

    def test_the_default_value_is_asked_for_by_its_empty_name(self) -> None:
        self.registry.put(PARTS, "", "string", "was")
        self.step(1, card(dec.U_REGISTRY_SET, (f"{KEY}::(default)",)), lambda: self.registry.put(PARTS, "", "string", "now"))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertEqual(self.registry.get(PARTS, ""), RegData("string", "was"))

    def test_a_removal_of_a_value_that_is_not_there_has_nothing_to_put_back(self) -> None:
        self.registry.add_key(*PARTS)
        before = self.step(1, card(dec.U_REGISTRY_REMOVE, self.target()))
        self.assertIn("Nothing to put back", self.undo.line(before))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_NOTHING))
        self.assertIsNone(self.registry.get(PARTS, "Flag"))

    def test_a_value_changed_since_asks_and_never_goes_over_without_a_yes(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.set_step(1, "Flag", RegData("dword", 0))
        self.registry.put(PARTS, "Flag", "dword", 5)                        # somebody else
        asked = self.undo.undo(1)
        self.assertEqual((asked.kind, asked.now, asked.back), (ASK, "5", "1"))
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 5))
        self.assertEqual(self.registry.count("write_value"), 0)             # nothing written by Undo until the owner says yes
        self.assertEqual(self.state(1), "done")                              # an ASK changes nothing and writes nothing
        self.assertEqual(self.yes(1), Outcome(UNDONE))
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 1))
        self.assertEqual(undo.decode_value(self.journal.read_kept(1, now=True) or b""), RegData("dword", 5))   # kept first

    def test_a_value_that_is_a_different_type_now_asks_too(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.set_step(1, "Flag", RegData("dword", 0))
        self.registry.put(PARTS, "Flag", "string", "0")                     # the same-looking data, another type
        self.assertEqual(self.undo.undo(1).kind, ASK)

    def test_a_removed_value_that_was_set_again_by_somebody_is_never_overwritten(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.step(1, card(dec.U_REGISTRY_REMOVE, self.target()), lambda: self.registry.values.clear())
        self.registry.put(PARTS, "Flag", "dword", 9)
        asked = self.undo.undo(1)
        self.assertEqual((asked.kind, asked.now, asked.back), (ASK, "9", "1"))
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 9))

    def test_a_value_that_is_back_already_is_undone_with_nothing_written(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.set_step(1, "Flag", RegData("dword", 0))
        self.registry.put(PARTS, "Flag", "dword", 1)                        # the owner put it back himself
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_NOTHING))
        self.assertEqual(self.registry.count("write_value"), 0)

    def test_a_link_and_a_type_that_cannot_be_put_back_are_cant_be_undone(self) -> None:
        self.registry.put(PARTS, "Odd", "dword", 1)
        self.registry.unknown.add((undo_key(PARTS), "odd"))
        self.assertIsNone(self.undo.prepare(card(dec.U_REGISTRY_SET, self.target("Odd"))))
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.registry.links.add(undo_key(PARTS))
        self.assertIsNone(self.undo.prepare(card(dec.U_REGISTRY_SET, self.target())))
        self.assertIsNone(self.undo.prepare(card(dec.U_REGISTRY_REMOVE, self.target())))

    def test_a_value_the_saved_form_cannot_bring_back_exactly_is_cant_be_undone(self) -> None:
        for kind, data in (("dword", 1 << 40), ("dword", -1), ("qword", 1 << 64), ("string", 5), ("multi_string", "ab"), ("binary", "text")):
            with self.subTest(kind=kind, data=data):
                self.registry.put(PARTS, "Odd", kind, data)
                self.assertIsNone(self.undo.prepare(card(dec.U_REGISTRY_SET, self.target("Odd"))))

    def test_a_value_over_one_megabyte_is_not_saved(self) -> None:
        self.registry.put(PARTS, "Big", "binary", b"\x01" * (1 << 20))
        self.assertIsNotNone(self.undo.prepare(card(dec.U_REGISTRY_SET, self.target("Big"))))
        self.registry.put(PARTS, "Big", "binary", b"\x01" * ((1 << 20) + 1))
        self.assertIsNone(self.undo.prepare(card(dec.U_REGISTRY_SET, self.target("Big"))))
        self.registry.put(PARTS, "Text", "string", "x" * ((1 << 19) + 1))
        self.assertIsNone(self.undo.prepare(card(dec.U_REGISTRY_SET, self.target("Text"))))

    def test_only_hkcu_in_the_policys_own_places_is_saved(self) -> None:
        for key in ("HKLM\\Software\\Test", "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run",
                    "HKCU\\Environment", "HKCU\\Software\\Classes\\x", "HKCR\\x"):
            with self.subTest(key=key):
                self.assertIsNone(self.undo.prepare(card(dec.U_REGISTRY_SET, (f"{key}::Flag",))))

    def test_what_is_wrong_in_the_targets_is_cant_be_undone_not_a_crash(self) -> None:
        for targets in ((), (f"{KEY}",), (f"{KEY}::a::b",), (f"{KEY}::Flag", f"{KEY}::Other"), ("", ), (5, ),   # type: ignore[arg-type]
                        (f"{KEY}::*",), (f"{KEY}::" + "x" * 2000,)):
            with self.subTest(targets=targets):
                self.assertIsNone(self.undo.prepare(card(dec.U_REGISTRY_SET, targets)))
        self.assertIsNone(self.undo.prepare(card("", self.target())))
        self.assertIsNone(self.undo.prepare(card(dec.U_SERVICE, self.target())))
        self.assertIsNone(self.undo.prepare(card(dec.U_RECYCLE, self.target())))
        self.assertIsNone(self.undo.prepare(dec.refusal(dec.K_LIMIT1)))

    # ---- what the card says ----------------------------------------------------------------------------------

    def line_of(self, kind: str, data: Any, name: str = "Flag", shape: str = dec.U_REGISTRY_SET) -> str:
        self.registry.put(PARTS, name, kind, data)
        before = self.undo.prepare(card(shape, self.target(name)))
        assert before is not None
        return self.undo.line(before)

    def test_the_line_says_what_it_puts_back(self) -> None:
        self.assertEqual(self.line_of("dword", 1), "Undo: puts it back to 1.")
        self.assertEqual(self.line_of("string", "dark"), "Undo: puts it back to dark.")
        self.assertEqual(self.line_of("dword", 1, shape=dec.U_REGISTRY_REMOVE), "Undo: puts the value back (1).")
        self.assertEqual(self.line_of("binary", b"abc", "Bin"), "Undo: puts it back to binary data (3 bytes).")
        self.registry.add_key(*PARTS)
        before = self.undo.prepare(card(dec.U_REGISTRY_SET, self.target("Nothing")))
        assert before is not None
        self.assertEqual(self.undo.line(before), "Undo: removes the value again (it wasn't set).")

    def test_a_long_value_is_cut_short_and_a_very_long_one_not_shown(self) -> None:
        shown = self.line_of("string", "abcdefghij" * 10)
        self.assertEqual(shown, "Undo: puts it back to " + "abcdefghij" * 3 + "abcdefghi\u2026.")
        self.assertNotIn("abcdefghij" * 5, shown)
        long = self.line_of("string", "a" * 5000, "Long")
        self.assertNotIn("aaaa", long)
        self.assertEqual(undo.value_words("Long", RegData("string", "a" * 5000)), "a long text (5000 characters)")
        self.assertEqual(undo.value_words("L", RegData("multi_string", ["x"] * 30)), "a list of 30 items")

    def test_a_secret_looking_value_is_never_shown_anywhere(self) -> None:
        for kind, data, name in (("string", SECRET, "Flag"), ("string", "my password is hunter2", "Flag"),
                                 ("string", "ordinary", "ApiPassword"), ("dword", 123456, "UserPassword"),
                                 ("multi_string", ["one", SECRET], "Flag"), ("string", "key=" + SECRET, "Flag"),
                                 ("string", "card 4111 1111 1111 1111", "Flag")):
            with self.subTest(data=data, name=name):
                self.assertEqual(undo.value_words(name, RegData(kind, data)), undo.NOT_SHOWN)
                if name != "Flag":                       # (the policy itself never lets a value of such a name be written)
                    self.assertIsNone(self.undo.prepare(card(dec.U_REGISTRY_SET, self.target(name))))
                    continue
                for shape in (dec.U_REGISTRY_SET, dec.U_REGISTRY_REMOVE):
                    line = self.line_of(kind, data, name, shape)
                    self.assertIn("doesn't show it", line)
                    self.assertNotIn("hunter2", line)
                    self.assertNotIn("ZZZZ", line)
                    self.assertNotIn("4111", line)
        self.assertEqual(undo.value_words("Flag", None), "not set")

    def test_a_secret_is_not_shown_in_the_question_either(self) -> None:
        self.registry.put(PARTS, "Flag", "string", "plain")
        self.set_step(1, "Flag", RegData("string", "changed"))
        self.registry.put(PARTS, "Flag", "string", SECRET)
        asked = self.undo.undo(1)
        self.assertEqual((asked.kind, asked.now, asked.back), (ASK, undo.NOT_SHOWN, "plain"))
        self.assertNotIn("ZZZZ", repr(asked) + asked.now + asked.back)

    def test_the_value_goes_through_the_look_tools_own_check(self) -> None:
        for kind, data in (("string", "plain"), ("dword", 7), ("string", SECRET), ("string", "password: x")):
            row = look.Look._value(look.RegValue("Flag", kind, data))
            shown = row.get("value")
            expect = undo.NOT_SHOWN if shown in (look.HIDDEN, look.ASK) else str(shown)
            self.assertEqual(undo.value_words("Flag", RegData(kind, data)), expect)

    # ---- the journal -------------------------------------------------------------------------------------------

    def test_the_before_state_is_in_the_journal_before_the_command_runs(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        before = self.undo.prepare(card(dec.U_REGISTRY_SET, self.target()))
        assert before is not None
        self.assertEqual(self.journal.records(), [])                       # prepare writes nothing
        self.undo.begin(1, before)
        item = self.journal.items()[1]
        self.assertEqual(item.state, "doing")
        self.assertEqual(item.doing.data["kind"], "dword")
        self.assertEqual(self.journal.read_kept(1), before.kept)
        self.assertEqual(undo.decode_value(before.kept), RegData("dword", 1))
        self.assertEqual(self.registry.count("write_value"), 0)

    def test_it_works_from_the_journal_alone_after_a_restart(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.set_step(1, "Flag", RegData("dword", 0))
        again = self.make_undo()                                            # a new process: nothing but the journal folder
        self.assertEqual(again.undo(1), Outcome(UNDONE))
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 1))
        self.assertEqual(again.undo(1), Outcome(REFUSED, fo.R_NOT_UNDOABLE))      # once

    def test_a_crash_after_the_doing_line_offers_ask_when_the_value_is_not_what_it_was(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        before = self.undo.prepare(card(dec.U_REGISTRY_SET, self.target()))
        assert before is not None
        self.undo.begin(1, before)
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_NOTHING))        # the command never ran
        self.registry.put(PARTS, "Flag", "dword", 0)                               # it ran, and the job died before "done"
        self.assertEqual(self.state(1), "undone")
        self.undo.begin(2, before)
        asked = self.undo.undo(2)
        self.assertEqual((asked.kind, asked.now, asked.back), (ASK, "0", "1"))
        self.assertEqual(self.yes(2), Outcome(UNDONE))
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 1))

    def test_a_failed_step_is_put_back_only_when_it_changed_something(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.step(1, card(dec.U_REGISTRY_SET, self.target()), ok=False)
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_NOTHING))

    def test_a_journal_line_that_names_another_key_is_judged_again_and_refused(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.set_step(1, "Flag", RegData("dword", 0))
        for key in ("HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run", "HKLM\\Software\\Test", "HKCU\\Environment",
                    "HKCU\\Software\\Classes\\x", "HKCU\\Software\\Anthropic\\Claude", "HKCU\\Software\\*"):
            with self.subTest(key=key):
                self.tamper(1, key=key)
                outcome = self.undo.undo(1)
                self.assertEqual(outcome.kind, REFUSED)
                self.assertTrue(outcome.reason.startswith("closed:"), outcome.reason)
                self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 0))
        self.tamper(1, key="HKCU\\Software\\Test", name="Run")                      # a value name the policy closes
        self.assertEqual(self.yes(1).kind, REFUSED)
        self.tamper(1, key="HKCU\\Software\\Other", name="Flag")                    # another place the policy allows: not what the command left
        self.assertEqual(self.undo.undo(1).kind, ASK)
        self.assertEqual(self.registry.count("write_value"), 0)
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 0))

    def test_kept_bytes_that_are_not_the_ones_saved_are_never_used(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.set_step(1, "Flag", RegData("dword", 0))
        (self.journal_root / "pc" / "job1-1.keep").write_bytes(undo.encode_value(RegData("dword", 666)))
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_SAVED_CHANGED))
        (self.journal_root / "pc" / "job1-1.keep").unlink()
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_SAVED_CHANGED))
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 0))
        self.assertEqual(self.state(1), "undo_refused")

    def test_a_write_that_fails_is_refused_and_leaves_the_value_as_it_is(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.set_step(1, "Flag", RegData("dword", 0))
        self.registry.fail_write = OSError(5, "no access")
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_FAILED))
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 0))
        self.assertEqual(self.state(1), "undo_refused")
        self.registry.fail_write = None
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))                        # and it can be tried again

    def test_a_key_that_became_a_link_is_refused(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.set_step(1, "Flag", RegData("dword", 0))
        self.registry.links.add(undo_key(PARTS))
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, "link"))

    def test_the_real_policys_registry_commands_are_all_understood(self) -> None:
        for row_id in ("ok_set_registry_taskbar", "ok_set_registry_mouse", "ok_set_registry_dark", "ok_set_registry_short_params",
                       "ok_new_registry_value", "ok_reg_add", "ok_remove_registry_value"):
            with self.subTest(row=row_id):
                decision = real_decision(row_id)
                self.assertEqual(decision.kind, dec.K_CARD)
                key, _, name = decision.targets[0].partition("::")
                parts = tuple(key.split("\\")[1:])
                self.registry.put(parts, name, "dword", 3)
                before = self.undo.prepare(decision)
                assert before is not None
                self.assertEqual(before.shape, decision.undo_shape)
                self.assertTrue(self.undo.line(before).startswith(("Undo:", "Nothing")))
                self.assertEqual(undo.decode_value(before.kept), RegData("dword", 3))


def undo_key(parts: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(part.casefold() for part in parts)


# ==========================================================================================================================
# A file that is written
# ==========================================================================================================================

class WriteFileTests(UndoCase):
    def write_step(self, seq: int, path: str, new: bytes) -> Before:
        decision = card(dec.U_FILE_WRITE, (path,), "Replaces the contents of a file")
        return self.step(seq, decision, lambda: self.put(path, new))

    def test_the_old_bytes_come_back_byte_for_byte(self) -> None:
        seq = 0
        for size, name in ((0, "empty"), (1, "one"), (4096, "block"), (1 << 20, "megabyte")):
            for number, old in enumerate((os.urandom(size), b"\r\n\x00\xff" * (size // 4))):
                with self.subTest(size=size, kind=number):
                    path = f"{ME}\\{name}{number}.txt"
                    self.put(path, old)
                    seq += 1
                    self.write_step(seq, path, b"new text")
                    self.assertEqual(self.read(path), b"new text")
                    self.assertEqual(self.undo.undo(seq), Outcome(UNDONE))
                    self.assertEqual(self.read(path), old)
                    self.assertEqual(self.tmp_files(ME), [])
                    self.assertEqual(self.state(seq), "undone")

    def test_the_old_bytes_and_their_hash_are_in_the_journal_before_the_command_runs(self) -> None:
        self.put(NOTES, b"old bytes")
        before = self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,)))
        assert before is not None
        self.undo.begin(1, before)
        self.assertEqual(self.journal.read_kept(1), b"old bytes")
        self.assertEqual(self.journal.items()[1].doing.data["sha"], undo.sha(b"old bytes"))
        self.assertEqual(self.journal.items()[1].doing.data["size"], 9)
        self.assertEqual(self.undo.line(before), "Undo: puts the file back as it was (9 bytes).")

    def test_the_new_hash_is_saved_after_the_command(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"newer")
        done = self.journal.items()[1].done
        self.assertEqual((done.data["there"], done.data["sha"], done.data["size"]), (True, undo.sha(b"newer"), 5))

    def test_a_file_changed_since_asks_and_keeps_what_was_there_before_it_goes_over(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"by the job")
        self.put(NOTES, b"by the owner, later")
        asked = self.undo.undo(1)
        self.assertEqual((asked.kind, asked.now, asked.back), (ASK, "a file of 19 bytes", "the old file (3 bytes)"))
        self.assertEqual(self.read(NOTES), b"by the owner, later")
        self.assertEqual(self.files.count("replace_bytes"), 0)
        self.assertIsNone(self.journal.read_kept(1, now=True))
        self.assertEqual(self.yes(1), Outcome(UNDONE))
        self.assertEqual(self.read(NOTES), b"old")
        self.assertEqual(self.journal.read_kept(1, now=True), b"by the owner, later")

    def test_the_bytes_that_were_there_are_kept_before_the_write_not_after(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"by the job")
        seen: list[Any] = []
        self.files.on_call = lambda method, path: seen.append((method, self.journal.read_kept(1, now=True),
                                                               [each.state for each in self.journal.records()][-1]
                                                               )) if method == "replace_bytes" else None
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertEqual(seen, [("replace_bytes", b"by the job", "doing")])      # kept, and its "doing" line written, first

    def test_a_file_that_is_gone_now_asks_and_is_made_again_on_a_yes(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        os.unlink(self.fake.real(NOTES))
        asked = self.undo.undo(1)
        self.assertEqual((asked.kind, asked.now), (ASK, "no file there"))
        self.assertFalse(self.there(NOTES))
        self.assertEqual(self.yes(1), Outcome(UNDONE))
        self.assertEqual(self.read(NOTES), b"old")

    def test_a_file_that_the_command_deleted_is_made_again_without_asking(self) -> None:
        self.put(NOTES, b"old")
        self.step(1, card(dec.U_FILE_WRITE, (NOTES,)), lambda: os.unlink(self.fake.real(NOTES)))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertEqual(self.read(NOTES), b"old")

    def test_a_file_that_is_back_to_the_old_bytes_is_not_written_again(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.put(NOTES, b"old")
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_NOTHING))
        self.assertEqual(self.files.count("replace_bytes"), 0)

    def test_a_folder_in_its_place_is_not_gone_over(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        os.unlink(self.fake.real(NOTES))
        self.folder(NOTES)
        self.assertEqual(self.yes(1), Outcome(REFUSED, fo.R_OCCUPIED))

    def test_a_full_disk_is_refused_and_the_file_is_left_as_it_is(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.files.fail_replace = OSError(errno.ENOSPC, "disk full")
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_DISK_FULL))
        self.assertEqual(self.read(NOTES), b"new")
        self.assertEqual(self.state(1), "undo_refused")
        self.files.fail_replace = PermissionError(errno.EACCES, "locked")
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_ACCESS))
        self.files.fail_replace = None
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertEqual(self.read(NOTES), b"old")

    def test_a_full_disk_in_the_real_write_leaves_no_temporary_file_and_the_old_file(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        with mock.patch.object(undo_win, "_replace_file", side_effect=OSError(errno.ENOSPC, "disk full")):
            self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_DISK_FULL))
        self.assertEqual(self.read(NOTES), b"new")
        self.assertEqual(self.tmp_files(ME), [])

    def test_when_the_journal_cannot_be_saved_nothing_is_changed(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        with mock.patch("os.fsync", side_effect=OSError(errno.ENOSPC, "disk full")):
            self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_JOURNAL))
        self.assertEqual(self.read(NOTES), b"new")
        self.assertEqual(self.files.count("replace_bytes"), 0)

    def test_a_file_over_the_cap_is_not_saved_and_one_that_grew_past_it_is_refused(self) -> None:
        with mock.patch.object(undo, "MAX_KEPT", 100):
            self.put(NOTES, b"x" * 100)
            self.assertIsNotNone(self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,))))
            self.put(NOTES, b"x" * 101)
            self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,))))
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.put(NOTES, b"y" * 200)
        with mock.patch.object(undo, "MAX_KEPT", 100):
            self.assertEqual(self.yes(1), Outcome(REFUSED, "too_big"))
        self.assertEqual(self.read(NOTES), b"y" * 200)
        self.assertEqual(pj.MAX_KEPT, 50 * 1024 * 1024)

    def test_what_cannot_be_saved(self) -> None:
        self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,))))                     # not there
        self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, (DOCS,))))                      # a folder
        self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, ())))
        self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES, NOTES))))
        self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, ("notes.txt",))))               # not a full path
        for path in (ME + "\\run.ps1", ME + "\\x.bat", "C:\\Windows\\win.ini", ME + "\\AppData\\Roaming\\Claude\\a.txt",
                     "C:\\JarvisApp\\data.txt", ME + "\\.ssh\\config.txt", "C:\\Program Files\\x\\a.txt"):
            self.put(path, b"x")
            with self.subTest(path=path):
                self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, (path,))))

    def test_a_file_with_more_than_one_hard_link_is_not_saved(self) -> None:
        self.put(NOTES, b"old")
        self.assertIsNotNone(self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,))))
        os.link(self.fake.real(NOTES), self.fake.real(ME + "\\other-name.txt"))
        self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,))))

    def test_a_junction_on_the_way_is_not_the_file_that_was_judged(self) -> None:
        self.put(DOCS + "\\Stuff\\x.txt", b"old")
        self.fake.junction(ME + "\\jlink", DOCS + "\\Stuff")
        self.addCleanup(lambda: os.rmdir(self.fake.real(ME + "\\jlink")) if os.path.isdir(self.fake.real(ME + "\\jlink")) else None)
        self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, (ME + "\\jlink\\x.txt",))))
        self.assertIsNotNone(self.undo.prepare(card(dec.U_FILE_WRITE, (DOCS + "\\Stuff\\x.txt",))))

    def test_a_file_swapped_for_a_link_while_the_card_waits_is_refused_and_nothing_is_written(self) -> None:
        path = DOCS + "\\Stuff\\x.txt"
        self.put(path, b"old")
        self.write_step(1, path, b"new")
        # the same place now leads somewhere else: the folder is a junction to another folder
        os.rename(self.fake.real(DOCS + "\\Stuff"), self.fake.real(DOCS + "\\Stuff-real"))
        self.folder(DOCS + "\\Elsewhere")
        self.put(DOCS + "\\Elsewhere\\x.txt", b"somebody else's")
        self.fake.junction(DOCS + "\\Stuff", DOCS + "\\Elsewhere")
        self.addCleanup(lambda: os.rmdir(self.fake.real(DOCS + "\\Stuff")) if os.path.isdir(self.fake.real(DOCS + "\\Stuff")) else None)
        self.assertEqual(self.yes(1), Outcome(REFUSED, "not_that_file"))
        self.assertEqual(self.read(DOCS + "\\Elsewhere\\x.txt"), b"somebody else's")
        self.assertEqual(self.files.count("replace_bytes"), 0)
        self.assertEqual(self.tmp_files(DOCS + "\\Elsewhere"), [])

    def test_a_file_that_became_a_symbolic_link_is_refused(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.put(ME + "\\target.txt", b"target")
        os.unlink(self.fake.real(NOTES))
        try:
            os.symlink(self.fake.real(ME + "\\target.txt"), self.fake.real(NOTES))
        except OSError:
            self.skipTest("this account may not make symbolic links")
        self.assertEqual(self.yes(1), Outcome(REFUSED, "link"))
        self.assertEqual(self.read(ME + "\\target.txt"), b"target")

    def test_a_journal_line_that_names_another_file_is_judged_again_and_refused(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        for path in ("C:\\Windows\\win.ini", ME + "\\AppData\\Roaming\\Claude\\a.txt", "C:\\JarvisApp\\data.txt", ME + "\\.ssh\\config.txt",
                     ME + "\\run.ps1", "C:\\Users\\other\\a.txt", "relative.txt", "\\\\server\\share\\a.txt", ME + "\\a*.txt", "HKCU\\Software\\x"):
            with self.subTest(path=path):
                self.tamper(1, path=path)
                outcome = self.yes(1)
                self.assertEqual(outcome.kind, REFUSED)
                self.assertTrue(outcome.reason.startswith("closed:") or outcome.reason == undo.R_NOT_PLACE, outcome.reason)
        self.assertEqual(self.files.count("replace_bytes"), 0)
        self.assertEqual(self.read(NOTES), b"new")

    def test_a_journal_line_that_names_another_allowed_place_is_never_written_without_a_yes(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.put(DOCS + "\\other.txt", b"mine")
        self.tamper(1, path=DOCS + "\\other.txt")                                         # an allowed place, but not what the command left
        asked = self.undo.undo(1)
        self.assertEqual((asked.kind, asked.now), (ASK, "a file of 4 bytes"))
        self.assertEqual(self.read(DOCS + "\\other.txt"), b"mine")
        self.assertEqual(self.files.count("replace_bytes"), 0)

    def test_kept_bytes_changed_on_disk_are_never_put_back(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        (self.journal_root / "pc" / "job1-1.keep").write_bytes(b"tampered")
        self.assertEqual(self.yes(1), Outcome(REFUSED, undo.R_SAVED_CHANGED))
        self.assertEqual(self.read(NOTES), b"new")

    def test_a_crash_between_doing_and_done_asks_when_the_file_is_not_the_old_one(self) -> None:
        self.put(NOTES, b"old")
        before = self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,)))
        assert before is not None
        self.undo.begin(1, before)
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_NOTHING))
        self.put(NOTES, b"half written")
        self.undo.begin(2, before)
        asked = self.undo.undo(2)
        self.assertEqual((asked.kind, asked.now), (ASK, "a file of 12 bytes"))
        self.assertEqual(self.read(NOTES), b"half written")
        self.assertEqual(self.yes(2), Outcome(UNDONE))
        self.assertEqual(self.read(NOTES), b"old")

    def test_a_job_that_wrote_the_same_file_twice_is_put_back_step_by_step(self) -> None:
        self.put(NOTES, b"zero")
        self.write_step(1, NOTES, b"one")
        self.write_step(2, NOTES, b"two")
        result = self.undo.undo_job()
        self.assertEqual((result.complete, [seq for seq, _ in result.results]), (True, [2, 1]))
        self.assertEqual(self.read(NOTES), b"zero")

    def test_the_real_policys_file_commands_are_understood(self) -> None:
        for row_id in ("ok_set_content_existing", "ok_add_content", "ok_replace_in_file"):
            with self.subTest(row=row_id):
                decision = real_decision(row_id)
                self.put(NOTES, b"before " + row_id.encode())
                before = self.undo.prepare(decision)
                assert before is not None
                self.assertEqual((before.shape, before.kept), (dec.U_FILE_WRITE, b"before " + row_id.encode()))


# ==========================================================================================================================
# A file or folder that is made, or copied
# ==========================================================================================================================

class MadeItemTests(UndoCase):
    def new_file(self, seq: int, path: str, data: bytes = b"made") -> Before:
        return self.step(seq, card(dec.U_NEW_ITEM, (path,), "Creates a new file"), lambda: self.put(path, data))

    def new_folder(self, seq: int, path: str) -> Before:
        return self.step(seq, card(dec.U_NEW_ITEM, (path,), "Creates a new folder"), lambda: self.folder(path))

    def test_a_new_file_goes_to_the_recycle_bin_and_nothing_is_deleted(self) -> None:
        before = self.new_file(1, ME + "\\newfile.txt")
        self.assertEqual(self.undo.line(before), "Undo: moves the new file to the Recycle Bin.")
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertFalse(self.there(ME + "\\newfile.txt"))
        self.assertEqual(self.bin.recycled, [ME + "\\newfile.txt"])
        self.assertEqual(self.bin.nuked, [])
        self.assertEqual(Path(self.bin.binned[0].slot).read_bytes(), b"made")                 # in the bin, not gone
        self.assertEqual(self.state(1), "undone")

    def test_a_new_folder_goes_to_the_recycle_bin(self) -> None:
        before = self.new_folder(1, DOCS + "\\Stuff2")
        self.assertEqual(self.undo.line(before), "Undo: moves the new folder to the Recycle Bin.")
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertFalse(self.there(DOCS + "\\Stuff2"))
        self.assertEqual(self.bin.recycled, [DOCS + "\\Stuff2"])

    def test_a_folder_that_now_holds_things_the_job_did_not_make_asks(self) -> None:
        self.new_folder(1, DOCS + "\\Stuff2")
        self.put(DOCS + "\\Stuff2\\mine.txt", b"the owner's own file")
        asked = self.undo.undo(1)
        self.assertEqual((asked.kind, asked.now), (ASK, "a folder"))
        self.assertTrue(self.there(DOCS + "\\Stuff2\\mine.txt"))
        self.assertEqual(self.bin.recycled, [])
        self.assertEqual(self.yes(1), Outcome(UNDONE))                     # still to the bin, never deleted
        self.assertEqual(self.bin.recycled, [DOCS + "\\Stuff2"])
        self.assertEqual(Path(self.bin.binned[0].slot, "mine.txt").read_bytes(), b"the owner's own file")

    def test_a_folder_the_job_filled_in_a_later_step_is_empty_again_once_that_step_is_undone(self) -> None:
        self.new_folder(1, DOCS + "\\Stuff2")
        self.new_file(2, DOCS + "\\Stuff2\\inside.txt")
        result = self.undo.undo_job()
        self.assertEqual((result.complete, [seq for seq, _ in result.results]), (True, [2, 1]))
        self.assertEqual(self.bin.recycled, [DOCS + "\\Stuff2\\inside.txt", DOCS + "\\Stuff2"])

    def test_a_file_changed_since_asks_and_a_file_put_back_to_the_same_bytes_does_not(self) -> None:
        self.new_file(1, ME + "\\newfile.txt", b"made")
        self.put(ME + "\\newfile.txt", b"made, then edited by the owner")
        self.assertEqual(self.undo.undo(1).kind, ASK)
        self.put(ME + "\\newfile.txt", b"made")                          # a new file of the same bytes (a later step put it back)
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))

    def test_something_else_in_the_place_asks(self) -> None:
        self.new_file(1, ME + "\\newfile.txt", b"made")
        os.unlink(self.fake.real(ME + "\\newfile.txt"))
        self.folder(ME + "\\newfile.txt")
        self.assertEqual(self.undo.undo(1).kind, ASK)
        self.assertEqual(self.bin.recycled, [])

    def test_a_made_file_that_is_gone_already_has_nothing_to_undo(self) -> None:
        self.new_file(1, ME + "\\newfile.txt")
        os.unlink(self.fake.real(ME + "\\newfile.txt"))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_NOTHING))

    def test_a_crash_before_done_offers_the_file_that_is_there_as_ask(self) -> None:
        before = self.undo.prepare(card(dec.U_NEW_ITEM, (ME + "\\newfile.txt",), "Creates a new file"))
        assert before is not None
        self.undo.begin(1, before)
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_NOTHING))                 # it never came
        self.undo.begin(2, before)
        self.put(ME + "\\newfile.txt", b"half")
        self.assertEqual(self.undo.undo(2).kind, ASK)
        self.assertEqual(self.yes(2), Outcome(UNDONE))

    def test_what_cannot_be_saved(self) -> None:
        make = lambda path: self.undo.prepare(card(dec.U_NEW_ITEM, (path,), "Creates a new file"))     # noqa: E731
        self.assertIsNotNone(make(ME + "\\fresh.txt"))
        self.put(ME + "\\there.txt")
        self.assertIsNone(make(ME + "\\there.txt"))                       # it is there: the command will not make it
        self.assertIsNone(make(ME + "\\no-such-folder\\x.txt"))           # its folder would be made on the way
        self.assertIsNone(make(ME + "\\run.ps1"))                         # a type that runs
        self.assertIsNone(make("C:\\Windows\\x.txt"))
        self.assertIsNone(self.undo.prepare(card(dec.U_NEW_ITEM, (), "Creates a new file")))
        self.assertIsNotNone(self.undo.prepare(card(dec.U_NEW_ITEM, (ME + "\\run.ps1",), "Creates a new folder")))   # a folder may have any name

    def test_the_bin_that_does_not_take_it_is_a_refusal_and_the_file_stays(self) -> None:
        self.new_file(1, ME + "\\newfile.txt")
        self.bin.error = fo.RecycleUnavailable(fo.R_BIN_OFF)
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_BIN_OFF))
        self.assertTrue(self.there(ME + "\\newfile.txt"))
        self.assertEqual(self.state(1), "undo_refused")
        self.bin.error = OSError(errno.EACCES, "in use")
        self.assertEqual(self.undo.undo(1).kind, REFUSED)
        self.bin.error = None
        self.bin.nuke = True                                              # Windows would delete it: the bin's own check stops it
        self.bin.refuse = True
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_WOULD_NUKE))
        self.assertTrue(self.there(ME + "\\newfile.txt"))
        self.assertEqual(self.bin.nuked, [])

    def test_a_journal_line_that_names_another_place_is_judged_again_and_refused(self) -> None:
        self.new_file(1, ME + "\\newfile.txt")
        for path in ("C:\\Windows\\x.txt", ME + "\\AppData\\Roaming\\Claude\\a.txt", "C:\\JarvisApp\\data.txt", ME + "\\.ssh\\id.txt",
                     ME + "\\run.ps1", "relative.txt", "C:\\Users\\other\\a.txt"):
            with self.subTest(path=path):
                self.put(path, b"x") if path.startswith(ME) else None
                self.tamper(1, path=path)
                outcome = self.yes(1)
                self.assertEqual(outcome.kind, REFUSED)
                self.assertTrue(outcome.reason.startswith("closed:"), outcome.reason)
        self.assertEqual(self.bin.recycled, [])

    def test_a_made_file_swapped_for_a_link_is_never_followed(self) -> None:
        self.folder(DOCS + "\\Stuff\\sub")
        self.new_file(1, DOCS + "\\Stuff\\sub\\made.txt")
        os.rename(self.fake.real(DOCS + "\\Stuff\\sub"), self.fake.real(DOCS + "\\Stuff\\sub-real"))
        self.folder(DOCS + "\\Stuff\\elsewhere")
        self.put(DOCS + "\\Stuff\\elsewhere\\made.txt", b"somebody else's")
        self.fake.junction(DOCS + "\\Stuff\\sub", DOCS + "\\Stuff\\elsewhere")
        self.addCleanup(lambda: os.rmdir(self.fake.real(DOCS + "\\Stuff\\sub")) if os.path.isdir(self.fake.real(DOCS + "\\Stuff\\sub")) else None)
        self.assertEqual(self.yes(1), Outcome(REFUSED, "not_that_file"))
        self.assertEqual(self.bin.recycled, [])

    def test_a_made_folder_swapped_for_a_link_while_the_card_waits_is_never_sent_to_the_bin(self) -> None:
        self.new_folder(1, DOCS + "\\Stuff2")
        self.put(DOCS + "\\Stuff\\precious.txt", b"precious")
        os.rmdir(self.fake.real(DOCS + "\\Stuff2"))
        self.fake.junction(DOCS + "\\Stuff2", DOCS + "\\Stuff")                       # the same name now leads to another folder
        self.addCleanup(lambda: os.rmdir(self.fake.real(DOCS + "\\Stuff2")) if os.path.isdir(self.fake.real(DOCS + "\\Stuff2")) else None)
        self.assertEqual(self.yes(1), Outcome(REFUSED, "link"))
        self.assertEqual(self.bin.recycled, [])
        self.assertEqual(self.read(DOCS + "\\Stuff\\precious.txt"), b"precious")
        self.assertEqual(self.bin.calls, [])

    def test_the_real_policys_new_item_commands_are_understood(self) -> None:
        for row_id, path, folder in (("ok_set_content_new", ME + "\\newfile.txt", False), ("ok_out_file", DOCS + "\\hello.txt", False),
                                     ("ok_new_folder", DOCS + "\\Stuff2", True), ("ok_new_file_name", DOCS + "\\todo.txt", False)):
            with self.subTest(row=row_id):
                decision = real_decision(row_id)
                before = self.undo.prepare(decision)
                assert before is not None
                self.assertEqual((before.data["path"], before.data["dir"]), (path, folder))
                self.undo.begin(1, before)
                (self.folder if folder else self.put)(path)
                self.undo.end(1, before, True, self.undo.settle(before))
                self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
                self.assertFalse(self.there(path))
                self.journal.path.unlink()
                for kept in (self.journal_root / "pc").glob("*.keep"):
                    kept.unlink()


class CopyTests(UndoCase):
    def copy_file_step(self, seq: int, source: str, landing: str) -> Before:
        return self.step(seq, card(dec.U_COPY, (source, landing), "Copies a file or folder"),
                         lambda: shutil.copy2(self.fake.real(source), self.fake.real(landing)))

    def test_a_copy_goes_to_the_recycle_bin_and_the_original_is_not_touched(self) -> None:
        self.put(NOTES, b"the original")
        before = self.copy_file_step(1, NOTES, DOCS + "\\notes-copy.txt")
        self.assertEqual(self.undo.line(before), "Undo: moves the copy to the Recycle Bin. The original is not touched.")
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertEqual(self.bin.recycled, [DOCS + "\\notes-copy.txt"])
        self.assertEqual(self.read(NOTES), b"the original")
        self.assertEqual(Path(self.bin.binned[0].slot).read_bytes(), b"the original")

    def test_a_copied_folder_goes_whole_and_one_with_something_added_asks(self) -> None:
        self.put(DOCS + "\\Stuff\\a.txt", b"a")
        self.put(DOCS + "\\Stuff\\b.txt", b"b")
        self.step(1, card(dec.U_COPY, (DOCS + "\\Stuff", ME + "\\Backup\\Stuff"), "Copies a file or folder"),
                  lambda: shutil.copytree(self.fake.real(DOCS + "\\Stuff"), self.fake.real(ME + "\\Backup\\Stuff")))
        self.put(ME + "\\Backup\\Stuff\\added.txt", b"later")
        self.assertEqual(self.undo.undo(1).kind, ASK)
        os.unlink(self.fake.real(ME + "\\Backup\\Stuff\\added.txt"))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertEqual(self.bin.recycled, [ME + "\\Backup\\Stuff"])
        self.assertTrue(self.there(DOCS + "\\Stuff\\a.txt"))

    def test_what_cannot_be_saved(self) -> None:
        self.put(NOTES, b"x")
        make = lambda source, landing: self.undo.prepare(card(dec.U_COPY, (source, landing)))        # noqa: E731
        self.assertIsNotNone(make(NOTES, DOCS + "\\c.txt"))
        self.assertIsNone(make(ME + "\\missing.txt", DOCS + "\\c.txt"))                              # no source
        self.put(DOCS + "\\c.txt")
        self.assertIsNone(make(NOTES, DOCS + "\\c.txt"))                                             # the copy would go over something
        self.assertIsNone(make(NOTES, DOCS + "\\nope\\c.txt"))
        self.assertIsNone(make(NOTES, DOCS + "\\c.ps1"))
        self.assertIsNone(make(NOTES, ME + "\\AppData\\Roaming\\Claude\\c.txt"))
        self.assertIsNone(self.undo.prepare(card(dec.U_COPY, (NOTES,))))

    def test_the_real_policys_copy_commands_are_understood(self) -> None:
        self.put(NOTES, b"original")
        for row_id, landing in (("ok_copy_item", DOCS + "\\notes-copy.txt"), ("ok_copy_into_folder", ME + "\\Backup\\notes.txt")):
            with self.subTest(row=row_id):
                before = self.undo.prepare(real_decision(row_id))
                assert before is not None
                self.assertEqual(before.data["path"], landing)


# ==========================================================================================================================
# A file or folder that is moved or renamed
# ==========================================================================================================================

class MoveTests(UndoCase):
    OLD, NEW = DOCS + "\\old.txt", DOCS + "\\older.txt"

    def move_step(self, seq: int, source: str, landing: str, what: str = "Moves a file or folder") -> Before:
        return self.step(seq, card(dec.U_MOVE, (source, landing), what),
                         lambda: os.rename(self.fake.real(source), self.fake.real(landing)))

    def test_a_moved_file_goes_back_where_it_was_with_the_same_bytes(self) -> None:
        self.put(self.OLD, b"old text")
        before = self.move_step(1, self.OLD, self.NEW)
        self.assertEqual(self.undo.line(before), "Undo: moves it back to where it was.")
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertEqual(self.read(self.OLD), b"old text")
        self.assertFalse(self.there(self.NEW))
        self.assertEqual(self.files.count("replace_bytes"), 0)

    def test_a_renamed_file_and_a_moved_folder_go_back(self) -> None:
        self.put(self.OLD, b"x")
        self.move_step(1, self.OLD, DOCS + "\\old2.txt", "Renames a file or folder")
        self.put(DOCS + "\\Stuff\\inner.txt", b"inner")
        self.move_step(2, DOCS + "\\Stuff", ME + "\\Backup\\Stuff")
        self.assertEqual(self.undo.undo_job().complete, True)
        self.assertEqual(self.read(self.OLD), b"x")
        self.assertEqual(self.read(DOCS + "\\Stuff\\inner.txt"), b"inner")

    def test_the_old_place_taken_by_something_new_is_never_overwritten(self) -> None:
        self.put(self.OLD, b"moved")
        self.move_step(1, self.OLD, self.NEW)
        self.put(self.OLD, b"a new file the owner made there")
        self.assertEqual(self.yes(1), Outcome(REFUSED, fo.R_OCCUPIED))
        self.assertEqual(self.read(self.OLD), b"a new file the owner made there")
        self.assertEqual(self.read(self.NEW), b"moved")
        self.assertEqual(self.state(1), "undo_refused")

    def test_the_folder_it_came_from_gone_is_refused(self) -> None:
        self.put(DOCS + "\\Stuff\\a.txt", b"moved")
        self.move_step(1, DOCS + "\\Stuff\\a.txt", ME + "\\Backup\\a.txt")
        os.rmdir(self.fake.real(DOCS + "\\Stuff"))
        self.assertEqual(self.yes(1), Outcome(REFUSED, fo.R_OLD_PLACE_GONE))
        self.assertEqual(self.read(ME + "\\Backup\\a.txt"), b"moved")

    def test_a_file_changed_after_the_move_asks(self) -> None:
        self.put(self.OLD, b"moved")
        self.move_step(1, self.OLD, self.NEW)
        self.put(self.NEW, b"edited after the move")
        asked = self.undo.undo(1)
        self.assertEqual((asked.kind, asked.now), (ASK, "a file of 21 bytes"))
        self.assertTrue(self.there(self.NEW))
        self.assertEqual(self.yes(1), Outcome(UNDONE))
        self.assertEqual(self.read(self.OLD), b"edited after the move")

    def test_a_file_that_is_not_where_the_command_put_it_is_refused(self) -> None:
        self.put(self.OLD, b"moved")
        self.move_step(1, self.OLD, self.NEW)
        os.rename(self.fake.real(self.NEW), self.fake.real(DOCS + "\\elsewhere.txt"))
        self.assertEqual(self.yes(1), Outcome(REFUSED, undo.R_NOT_PLACE))

    def test_a_move_that_never_happened_has_nothing_to_undo(self) -> None:
        self.put(self.OLD, b"x")
        before = self.undo.prepare(card(dec.U_MOVE, (self.OLD, self.NEW)))
        assert before is not None
        self.undo.begin(1, before)
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_NOTHING))
        self.assertEqual(self.read(self.OLD), b"x")

    def test_a_crash_after_the_move_before_done_asks(self) -> None:
        self.put(self.OLD, b"x")
        before = self.undo.prepare(card(dec.U_MOVE, (self.OLD, self.NEW)))
        assert before is not None
        self.undo.begin(1, before)
        os.rename(self.fake.real(self.OLD), self.fake.real(self.NEW))
        self.assertEqual(self.undo.undo(1).kind, ASK)
        self.assertEqual(self.yes(1), Outcome(UNDONE))
        self.assertEqual(self.read(self.OLD), b"x")

    def test_a_move_across_a_volume_that_cannot_be_renamed_back_is_refused_and_nothing_is_lost(self) -> None:
        self.put(self.OLD, b"moved")
        self.move_step(1, self.OLD, self.NEW)
        self.files.fail_rename = OSError(errno.EXDEV, "another volume")
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_FAILED))
        self.files.fail_rename = FileExistsError(errno.EEXIST, "exists")
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_NAME_CLASH))
        self.assertEqual(self.read(self.NEW), b"moved")

    def test_what_cannot_be_saved(self) -> None:
        self.put(self.OLD, b"x")
        make = lambda source, landing: self.undo.prepare(card(dec.U_MOVE, (source, landing)))          # noqa: E731
        self.assertIsNotNone(make(self.OLD, self.NEW))
        self.assertIsNone(make(DOCS + "\\missing.txt", self.NEW))
        self.put(self.NEW, b"there")
        self.assertIsNone(make(self.OLD, self.NEW))                                                      # it would land on something
        self.assertIsNone(make(self.OLD, DOCS + "\\x.ps1"))
        self.assertIsNone(make(self.OLD, ME + "\\AppData\\Roaming\\Claude\\x.txt"))
        self.assertIsNone(make(DOCS, ME + "\\Backup\\Documents"))                                       # a top folder of the owner
        self.assertIsNone(make(ME, "C:\\Elsewhere"))
        self.assertIsNone(self.undo.prepare(card(dec.U_MOVE, (self.OLD,))))

    def test_a_journal_line_that_names_another_place_is_judged_again_and_refused(self) -> None:
        self.put(self.OLD, b"x")
        self.move_step(1, self.OLD, self.NEW)
        for field in ("src", "dst"):
            for path in ("C:\\Windows\\x.txt", ME + "\\AppData\\Roaming\\Claude\\a.txt", "C:\\JarvisApp\\data.txt", ME + "\\run.ps1", "rel.txt"):
                with self.subTest(field=field, path=path):
                    self.tamper(1, **{field: path})
                    outcome = self.yes(1)
                    self.assertEqual(outcome.kind, REFUSED)
                    self.assertTrue(outcome.reason.startswith("closed:"), outcome.reason)
                    self.tamper(1, src=self.OLD, dst=self.NEW)
        self.assertEqual(self.read(self.NEW), b"x")
        self.assertEqual(self.files.count("rename"), 0)

    def test_a_folder_that_the_policy_never_lets_move_is_not_moved_back_either(self) -> None:
        self.put(DOCS + "\\Stuff\\a.txt", b"x")
        self.move_step(1, DOCS + "\\Stuff", ME + "\\Backup\\Stuff")
        self.tamper(1, src=ME + "\\Documents", dst=ME + "\\Backup\\Stuff")
        self.assertEqual(self.yes(1).kind, REFUSED)
        self.assertTrue(self.there(ME + "\\Backup\\Stuff\\a.txt"))

    def test_the_real_policys_move_commands_are_understood(self) -> None:
        self.put(DOCS + "\\old.txt", b"x")
        for row_id in ("ok_move_item", "ok_rename_item"):
            with self.subTest(row=row_id):
                before = self.undo.prepare(real_decision(row_id))
                assert before is not None
                self.assertEqual(before.data["src"], DOCS + "\\old.txt")
        self.folder(DOCS + "\\Stuff\\sub")
        self.assertIsNotNone(self.undo.prepare(real_decision("b2_d_move_subfolder_ok")))


# ==========================================================================================================================
# A whole job, the bound, the logs
# ==========================================================================================================================

class JobTests(UndoCase):
    def three_steps(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.put(NOTES, b"zero")
        self.step(1, card(dec.U_REGISTRY_SET, (f"{KEY}::Flag",)), lambda: self.registry.put(PARTS, "Flag", "dword", 0))
        self.step(2, card(dec.U_FILE_WRITE, (NOTES,)), lambda: self.put(NOTES, b"one"))
        self.step(3, card(dec.U_NEW_ITEM, (ME + "\\made.txt",), "Creates a new file"), lambda: self.put(ME + "\\made.txt", b"m"))

    def test_the_whole_job_is_put_back_newest_first(self) -> None:
        self.three_steps()
        order: list[str] = []
        self.files.on_call = lambda method, path: order.append(method + ":" + path) if method in ("replace_bytes",) else None
        real_recycle = self.bin.recycle
        self.bin.recycle = lambda path, identity=None: (order.append("recycle:" + path), real_recycle(path, identity))[1]   # type: ignore[method-assign]
        result = self.undo.undo_job()
        self.assertEqual((result.complete, result.stopped), (True, 0))
        self.assertEqual([(seq, outcome.kind) for seq, outcome in result.results], [(3, UNDONE), (2, UNDONE), (1, UNDONE)])
        self.assertEqual(order, ["recycle:" + ME + "\\made.txt", "replace_bytes:" + NOTES])
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 1))
        self.assertEqual(self.read(NOTES), b"zero")
        self.assertFalse(self.there(ME + "\\made.txt"))
        self.assertEqual({seq: item.state for seq, item in self.journal.items().items()}, {1: "undone", 2: "undone", 3: "undone"})
        self.assertEqual(self.undo.undo_job(), undo.JobUndo((), 0))                    # nothing is left to put back

    def test_it_stops_at_the_first_refusal_and_says_which_step(self) -> None:
        self.three_steps()
        self.bin.error = fo.RecycleUnavailable(fo.R_BIN_OFF)
        result = self.undo.undo_job()
        self.assertEqual((result.complete, result.stopped), (False, 3))
        self.assertEqual(result.results, ((3, Outcome(REFUSED, fo.R_BIN_OFF)),))
        self.assertEqual(self.read(NOTES), b"one")                                     # step 2 was not touched
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 0))
        self.bin.error = None
        self.assertEqual(self.undo.undo_job().complete, True)                          # the next click carries on

    def test_it_stops_when_a_step_needs_the_owners_word_and_goes_on_with_it(self) -> None:
        self.three_steps()
        self.put(NOTES, b"changed by the owner")
        result = self.undo.undo_job()
        self.assertEqual((result.stopped, [(seq, outcome.kind) for seq, outcome in result.results]), (2, [(3, UNDONE), (2, ASK)]))
        again = self.undo.undo_job(confirmed={2: result.results[-1][1].token})
        self.assertEqual((again.complete, [seq for seq, _ in again.results]), (True, [2, 1]))
        self.assertEqual(self.read(NOTES), b"zero")

    def test_it_works_from_the_journal_alone_after_a_restart_and_skips_what_is_undone(self) -> None:
        self.three_steps()
        self.assertEqual(self.undo.undo(3), Outcome(UNDONE))
        again = self.make_undo()
        result = again.undo_job()
        self.assertEqual([seq for seq, _ in result.results], [2, 1])
        self.assertEqual(again.undo(2), Outcome(REFUSED, fo.R_NOT_UNDOABLE))

    def test_a_job_that_died_mid_command_leaves_a_doing_line_that_is_offered_as_ask(self) -> None:
        self.put(NOTES, b"zero")
        before = self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,)))
        assert before is not None
        self.undo.begin(1, before)
        self.put(NOTES, b"zero, and a half")
        asked = self.undo.undo_job()
        self.assertEqual(asked.stopped, 1)
        self.assertEqual(self.undo.undo_job(confirmed={1: asked.results[-1][1].token}).complete, True)
        self.assertEqual(self.read(NOTES), b"zero")

    def test_a_step_that_is_not_in_the_journal_is_refused(self) -> None:
        self.assertEqual(self.undo.undo(7), Outcome(REFUSED, undo.R_NO_STEP))
        self.journal.append(pj.PcRecord(1, dec.U_FILE_WRITE, pj.DONE))                  # a "done" with no "doing" before it
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_NO_STEP))
        self.assertEqual(self.undo.undo_job(), undo.JobUndo(((1, Outcome(REFUSED, undo.R_NO_STEP)),), 1))      # a step it can't read stops it

    def test_when_the_doing_line_of_an_undo_cannot_be_saved_nothing_is_changed(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.step(1, card(dec.U_REGISTRY_SET, (f"{KEY}::Flag",)), lambda: self.registry.put(PARTS, "Flag", "dword", 0))
        self.put(NOTES, b"zero")
        self.step(2, card(dec.U_FILE_WRITE, (NOTES,)), lambda: self.put(NOTES, b"one"))
        real = self.undo.ctx.journal.append

        def append(record: pj.PcRecord) -> pj.PcRecord:
            if record.undo and record.state == pj.DOING:
                raise dj.JournalError(28, "full")
            return real(record)

        self.undo.ctx.journal.append = append                                          # type: ignore[method-assign]
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_JOURNAL))
        self.assertEqual(self.undo.undo(2), Outcome(REFUSED, fo.R_JOURNAL))
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 0))
        self.assertEqual((self.registry.count("write_value"), self.files.count("replace_bytes")), (0, 0))
        self.assertEqual(self.read(NOTES), b"one")

    def test_the_end_of_a_job_with_a_full_journal_is_still_an_answer(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.step(1, card(dec.U_REGISTRY_SET, (f"{KEY}::Flag",)), lambda: self.registry.put(PARTS, "Flag", "dword", 0))
        real = self.undo.ctx.journal.append

        def append(record: pj.PcRecord) -> pj.PcRecord:
            if record.state == pj.UNDONE:
                raise dj.JournalError(28, "full")
            return real(record)

        self.undo.ctx.journal.append = append                                          # type: ignore[method-assign]
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 1))

    def test_the_write_ahead_order_is_keep_then_doing_then_the_command(self) -> None:
        self.put(NOTES, b"zero")
        seen: list[Any] = []
        before = self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,)))
        assert before is not None
        real_fsync = os.fsync

        def fsync(descriptor: int) -> None:
            folder = self.journal_root / "pc"
            seen.append((sorted(each.name for each in folder.iterdir()), self.journal.path.exists() and self.journal.path.read_bytes().count(b"\n")))
            real_fsync(descriptor)

        with mock.patch("os.fsync", side_effect=fsync):
            self.undo.begin(1, before)
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0][1], 0)                                            # the kept bytes are synced before any line is written
        self.assertEqual(seen[1], (["job1-1.keep", "job1.jsonl"], 1))             # the "doing" line is synced, after the kept bytes were renamed in
        self.assertEqual(sorted(p.name for p in (self.journal_root / "pc").iterdir()), ["job1-1.keep", "job1.jsonl"])
        self.assertEqual(self.journal.items()[1].state, "doing")

    def test_a_begin_that_cannot_be_saved_raises_so_the_command_cannot_run(self) -> None:
        self.put(NOTES, b"zero")
        before = self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,)))
        assert before is not None
        with mock.patch("os.fsync", side_effect=OSError(errno.ENOSPC, "full")), self.assertRaises(dj.JournalError):
            self.undo.begin(1, before)
        self.assertEqual(self.journal.records(), [])


class BoundTests(UndoCase):
    limit_s = 0.4

    def test_a_disk_that_hangs_is_cant_be_undone_not_a_hung_card(self) -> None:
        self.put(NOTES, b"zero")
        self.files.hang.set()
        started = time.monotonic()
        self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,))))
        self.assertLess(time.monotonic() - started, 3.0)

    def test_an_undo_that_hangs_is_refused_in_time(self) -> None:
        self.put(NOTES, b"zero")
        self.step(1, card(dec.U_FILE_WRITE, (NOTES,)), lambda: self.put(NOTES, b"one"))
        self.files.hang.set()
        started = time.monotonic()
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_TOO_LONG))
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertEqual(self.read(NOTES), b"one")

    def test_a_registry_that_hangs_is_bounded_too(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.step(1, card(dec.U_REGISTRY_SET, (f"{KEY}::Flag",)), lambda: self.registry.put(PARTS, "Flag", "dword", 0))
        self.registry.hang.set()
        self.assertIsNone(self.undo.prepare(card(dec.U_REGISTRY_SET, (f"{KEY}::Flag",))))
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_TOO_LONG))
        self.assertEqual(self.undo.settle(Before(dec.U_REGISTRY_SET, {"key": KEY, "name": "Flag"})), {})

    def test_a_call_waits_for_a_place_instead_of_being_refused(self) -> None:
        workers = [threading.Thread(target=lambda: self.undo.ctx.run(lambda: time.sleep(0.25)), daemon=True) for _ in range(undo.MAX_BUSY)]
        for worker in workers:
            worker.start()
        time.sleep(0.05)                                                            # all four places are taken ...
        began = time.monotonic()
        self.assertEqual(self.undo.ctx.run(lambda: "done"), "done")                 # ... the fifth waits for one, and is not refused
        self.assertGreater(time.monotonic() - began, 0.1)
        for worker in workers:
            worker.join(5)

    def test_a_call_that_finds_every_place_stuck_is_refused_after_the_limit(self) -> None:
        gate = threading.Event()
        self.addCleanup(gate.set)
        hold_places(self.undo.ctx, gate)
        time.sleep(0.05)
        began = time.monotonic()
        with self.assertRaises(undo.TimedOut):
            self.undo.ctx.run(lambda: "never")
        self.assertGreaterEqual(time.monotonic() - began, 0.3)                      # (it waited the limit, 0.4 s)
        self.assertLess(time.monotonic() - began, 3.0)

    def test_parallel_prepares_all_get_their_before_state(self) -> None:
        self.put(NOTES, b"zero")
        self.files.on_call = lambda method, path: time.sleep(0.02)
        results: list[Any] = []
        threads = [threading.Thread(target=lambda: results.append(self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,)))), daemon=True)
                   for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(len(results), 8)
        self.assertTrue(all(each is not None for each in results))

    def test_the_stuck_calls_never_pile_up_without_end(self) -> None:
        self.put(NOTES, b"zero")
        self.files.hang.set()
        for _ in range(undo.MAX_BUSY + 3):
            self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,))))
        self.assertLessEqual(self.files.count("read"), undo.MAX_BUSY)               # the rest were refused without a thread
        self.files.gate.set()
        time.sleep(0.3)                                                             # the stuck ones end and give their places back
        self.files.hang.clear()
        self.assertIsNotNone(self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,))))

    def test_a_seam_that_breaks_is_an_answer_not_a_crash(self) -> None:
        self.put(NOTES, b"zero")
        self.step(1, card(dec.U_FILE_WRITE, (NOTES,)), lambda: self.put(NOTES, b"one"))
        with mock.patch.object(self.files, "read", side_effect=RuntimeError("boom")):
            self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_FAILED))
            self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,))))
            self.assertEqual(self.undo.settle(Before(dec.U_FILE_WRITE, {"path": NOTES})), {})


class LogTests(UndoCase):
    def test_a_whole_job_logs_shapes_outcomes_and_counts_never_a_path_a_value_or_bytes(self) -> None:
        path = ME + "\\sentinel-name.txt"
        self.put(path, b"SENTINEL-BYTES-OLD")
        self.registry.put(("Software", "SentinelKey"), "SentinelName", "string", SENTINEL)
        with self.assertLogs(level="DEBUG") as logs:
            logging.getLogger("start").info("start")
            self.step(1, card(dec.U_FILE_WRITE, (path,)), lambda: self.put(path, b"SENTINEL-BYTES-NEW"))
            self.step(2, card(dec.U_REGISTRY_SET, ("HKCU\\Software\\SentinelKey::SentinelName",)),
                      lambda: self.registry.put(("Software", "SentinelKey"), "SentinelName", "string", "SENTINEL-NEW"))
            self.step(3, card(dec.U_NEW_ITEM, (ME + "\\sentinel-new.txt",), "Creates a new file"), lambda: self.put(ME + "\\sentinel-new.txt"))
            self.tamper(1, path="C:\\Windows\\sentinel.txt")
            self.undo.undo_job()
            self.tamper(1, path=path)
            self.undo.undo_job()
            self.assertIsNone(self.undo.prepare(card(dec.U_FILE_WRITE, (ME + "\\missing-sentinel.txt",))))
        text = "\n".join(record.getMessage() + " " + str(record.args) for record in logs.records)
        for forbidden in ("sentinel", "SENTINEL", "Sentinel", "C:\\", "HKCU", "Users"):
            self.assertNotIn(forbidden, text, forbidden)
        self.assertIn("PC undo", text)

    def test_the_reprs_show_no_contents(self) -> None:
        before = Before(dec.U_FILE_WRITE, {"path": "C:\\sentinel"}, b"SENTINEL")
        self.assertEqual(repr(before), "Before(write_file)")
        for shown in (repr(Outcome(ASK, "", "SENTINEL-NOW", "SENTINEL-BACK")), repr(self.undo), repr(self.undo.ctx), repr(RegData("string", "SENTINEL")),
                      repr(undo.Facts(False, 1, 2, 3, 4))):
            self.assertNotIn("SENTINEL", shown)


# ==========================================================================================================================
# The fix round: where the bytes go back, a timed-out Undo, one Undo at a time, the owner's yes, what a line shows
# ==========================================================================================================================

class FixCase(UndoCase):
    def write_step(self, seq: int, path: str, new: bytes) -> Before:
        return self.step(seq, card(dec.U_FILE_WRITE, (path,), "Replaces the contents of a file"), lambda: self.put(path, new))

    def new_file(self, seq: int, path: str, data: bytes = b"made") -> Before:
        return self.step(seq, card(dec.U_NEW_ITEM, (path,), "Creates a new file"), lambda: self.put(path, data))

    def new_folder(self, seq: int, path: str) -> Before:
        return self.step(seq, card(dec.U_NEW_ITEM, (path,), "Creates a new folder"), lambda: self.folder(path))

    def move_step(self, seq: int, source: str, landing: str) -> Before:
        return self.step(seq, card(dec.U_MOVE, (source, landing), "Moves a file or folder"),
                         lambda: os.rename(self.fake.real(source), self.fake.real(landing)))

    def swap_for_junction(self, area: str, closed: str) -> None:
        """What an attacker does in the milliseconds after the last check: the folder becomes a junction to a closed one."""
        os.rename(self.fake.real(area), self.fake.real(area) + "-real")
        self.fake.junction(area, closed)
        self.addCleanup(lambda: os.path.isjunction(self.fake.real(area)) and os.rmdir(self.fake.real(area)))

    def wait_free(self, undo: PcUndo | None = None) -> None:
        """Until the stuck worker of an earlier Undo is over."""
        gate = (undo or self.undo).ctx.gate
        deadline = time.monotonic() + 8
        while gate.locked() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(gate.locked())

    def lines(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.journal.path.read_text("ascii").splitlines() if line.strip()]


# ---- 1, 2: the folder is held and compared before anything is written ----------------------------------------------------

class PutBackPlaceTests(FixCase):
    def setUp(self) -> None:
        super().setUp()
        self.folder("C:\\JarvisApp")
        self.folder(DOCS + "\\Stuff\\area")
        self.path = DOCS + "\\Stuff\\area\\n.txt"

    def test_a_folder_swapped_for_a_junction_after_the_last_check_gets_nothing(self) -> None:
        self.put(self.path, b"old")
        self.write_step(1, self.path, b"new")
        self.put("C:\\JarvisApp\\n.txt", b"JARVIS-OWN")
        self.files.on_call = lambda method, path: self.swap_for_junction(DOCS + "\\Stuff\\area", "C:\\JarvisApp") \
            if method == "replace_bytes" else None
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, "link"))
        self.assertEqual(self.read("C:\\JarvisApp\\n.txt"), b"JARVIS-OWN")
        self.assertEqual(sorted(os.listdir(self.fake.real("C:\\JarvisApp"))), ["n.txt"])                     # not even a temporary file
        self.assertEqual(self.read(DOCS + "\\Stuff\\area-real\\n.txt"), b"new")

    def test_the_same_when_the_file_is_gone_and_would_be_made_again(self) -> None:
        self.put(self.path, b"old")
        self.write_step(1, self.path, b"new")
        os.unlink(self.fake.real(self.path))
        self.files.on_call = lambda method, path: self.swap_for_junction(DOCS + "\\Stuff\\area", "C:\\JarvisApp") \
            if method == "replace_bytes" else None
        self.assertEqual(self.yes(1), Outcome(REFUSED, "link"))
        self.assertEqual(os.listdir(self.fake.real("C:\\JarvisApp")), [])


def _junction(target: str, link: str) -> None:
    import _winapi

    _winapi.CreateJunction(target, link)


class PutBackWinTests(unittest.TestCase):
    """undo_win.replace_bytes_of on real files in a temporary folder."""

    def setUp(self) -> None:
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix="pc-putback-")))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.outer = self.root / "outer"
        self.area = self.outer / "area"
        self.area.mkdir(parents=True)

    def test_the_folder_and_every_folder_above_it_cannot_be_swapped_while_the_bytes_go_back(self) -> None:
        path = self.area / "a.txt"
        path.write_bytes(b"old")
        tried: list[str] = []

        def look() -> None:                                  # after the temporary file is closed, right before the replace
            for folder in (self.area, self.outer, self.root):
                try:
                    os.rename(folder, str(folder) + "-moved")
                except OSError:
                    tried.append("held")
                else:
                    tried.append("RENAMED")
                    os.rename(str(folder) + "-moved", folder)

        with mock.patch.object(undo_win, "_stop_if_cancelled", side_effect=look):
            undo_win.replace_bytes_of(str(path), b"new")
            undo_win.replace_bytes_of(str(self.area / "fresh.txt"), b"made")                  # nothing there: held the same
        self.assertEqual(tried, ["held"] * 6)
        self.assertEqual((path.read_bytes(), (self.area / "fresh.txt").read_bytes()), (b"new", b"made"))
        os.rename(self.area, str(self.area) + "-after")                                      # let go again at the end
        os.rename(str(self.area) + "-after", self.area)

    def test_a_folder_that_is_a_junction_is_refused_and_nothing_is_written_through_it(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "x.txt").write_bytes(b"theirs")
        link = self.root / "link"
        _junction(str(elsewhere), str(link))
        self.addCleanup(lambda: os.rmdir(link))
        for name in ("x.txt", "new.txt"):
            with self.assertRaises(FileRefused) as caught:
                undo_win.replace_bytes_of(str(link / name), b"mine")
            self.assertEqual(caught.exception.reason, "link")
        self.assertEqual(sorted(os.listdir(elsewhere)), ["x.txt"])
        self.assertEqual((elsewhere / "x.txt").read_bytes(), b"theirs")

    def test_a_folder_that_is_not_there_is_an_error_and_nothing_is_made(self) -> None:
        with self.assertRaises(FileNotFoundError):
            undo_win.replace_bytes_of(str(self.root / "nope" / "a.txt"), b"x")
        self.assertFalse((self.root / "nope").exists())

    def test_the_streams_and_attributes_of_the_file_stay(self) -> None:
        import ctypes

        path = self.area / "a.txt"
        path.write_bytes(b"old")
        try:
            with open(str(path) + ":Zone.Identifier", "w") as stream:
                stream.write("[ZoneTransfer]\nZoneId=3\n")
        except OSError:
            self.skipTest("this disk has no alternate streams")
        self.assertTrue(ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x2))              # hidden
        before = os.stat(path)
        undo_win.replace_bytes_of(str(path), b"new bytes")
        self.assertEqual(path.read_bytes(), b"new bytes")
        with open(str(path) + ":Zone.Identifier") as stream:
            self.assertIn("ZoneId=3", stream.read())                                          # the mark of the web
        self.assertTrue(ctypes.windll.kernel32.GetFileAttributesW(str(path)) & 0x2)           # still hidden
        self.assertEqual(int(os.stat(path).st_ctime_ns), int(before.st_ctime_ns))             # the same file's creation time
        self.assertEqual(os.listdir(self.area), ["a.txt"])

    def test_a_cancelled_undo_writes_nothing_and_leaves_no_temporary_file(self) -> None:
        path = self.area / "a.txt"
        path.write_bytes(b"old")
        with mock.patch.object(undo_win, "cancelled", return_value=True), self.assertRaises(undo.TimedOut):
            undo_win.replace_bytes_of(str(path), b"new")
        with mock.patch.object(undo_win, "cancelled", return_value=True), self.assertRaises(undo.TimedOut):
            undo_win.rename_of(str(path), str(self.area / "b.txt"))
        self.assertEqual((path.read_bytes(), os.listdir(self.area)), (b"old", ["a.txt"]))

    def test_the_facts_of_a_file_are_the_ones_the_backend_reports(self) -> None:
        """So an identity made from them is the Recycle Bin's own (the bin compares it once more before its call)."""
        (self.area / "a.txt").write_bytes(b"12345")
        for path in (self.area / "a.txt", self.area):
            facts = undo_win.inspect_of(str(path))
            assert facts is not None
            info = os.lstat(path)
            self.assertEqual((facts.volume, facts.file_id, facts.mtime_ns, facts.is_dir),
                             (int(info.st_dev), int(info.st_ino), int(info.st_mtime_ns), path.is_dir()))
        self.assertEqual(undo_win.inspect_of(str(self.area / "a.txt")).size, 5)                # type: ignore[union-attr]

    def test_everything_under_a_folder_is_listed_and_a_link_is_not_entered(self) -> None:
        (self.area / "sub").mkdir()
        (self.area / "sub" / "b.txt").write_bytes(b"bb")
        (self.area / "a.txt").write_bytes(b"a")
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "far.txt").write_bytes(b"f")
        _junction(str(elsewhere), str(self.area / "link"))
        self.addCleanup(lambda: os.rmdir(self.area / "link"))
        rows = undo_win.tree_of(str(self.area), 50) or []
        self.assertEqual(sorted(name for name, _size, _time in rows), ["a.txt", "link", "sub\\", "sub\\b.txt"])
        self.assertEqual({name: size for name, size, _time in rows}["link"], -1)
        self.assertIsNone(undo_win.tree_of(str(self.area), 3))
        with self.assertRaises(FileRefused):
            undo_win.tree_of(str(self.area / "a.txt"), 50)


# ---- 3: a timed-out Undo changes nothing more ----------------------------------------------------------------------------

class LateWorkerTests(FixCase):
    limit_s = 0.4

    def test_a_file_write_that_wakes_up_after_the_timeout_changes_nothing(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        gate = threading.Event()
        real_replace = self.files.replace_bytes
        self.files.replace_bytes = lambda path, data: (gate.wait(20), real_replace(path, data))[1]            # type: ignore[method-assign]
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_TOO_LONG))
        self.put(NOTES, b"the owner edits it himself")
        gate.set()
        self.wait_free()
        self.assertEqual(self.read(NOTES), b"the owner edits it himself")
        self.assertEqual(self.tmp_files(ME), [])

    def test_a_bin_call_that_wakes_up_after_the_timeout_leaves_the_owners_new_file_alone(self) -> None:
        self.new_file(1, ME + "\\n.txt")
        gate = threading.Event()
        real_recycle = self.bin.recycle
        self.bin.recycle = lambda path, identity=None: (gate.wait(20), real_recycle(path, identity))[1]       # type: ignore[method-assign]
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_TOO_LONG))
        os.unlink(self.fake.real(ME + "\\n.txt"))
        self.put(ME + "\\n.txt", b"the owner's own new file with the same name")
        gate.set()
        self.wait_free()
        self.assertTrue(self.there(ME + "\\n.txt"))
        self.assertEqual(self.bin.recycled, [])

    def test_a_registry_write_that_wakes_up_after_the_timeout_changes_nothing(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.step(1, card(dec.U_REGISTRY_SET, (f"{KEY}::Flag",)), lambda: self.registry.put(PARTS, "Flag", "dword", 0))
        gate = threading.Event()
        real_write = self.registry.write_value
        self.registry.write_value = lambda parts, name, value: (gate.wait(20), real_write(parts, name, value))[1]   # type: ignore[method-assign]
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_TOO_LONG))
        self.registry.put(PARTS, "Flag", "dword", 99)
        gate.set()
        self.wait_free()
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 99))

    def test_a_worker_that_wakes_up_between_two_steps_keeps_nothing_and_writes_no_line(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.put(NOTES, b"changed after")                                  # an ASK is not enough: the yes goes on to keep and write
        asked = self.undo.undo(1)
        gate = threading.Event()
        self.files.on_call = lambda method, path: gate.wait(20) if method == "read" else None
        lines_before = len(self.lines())
        self.assertEqual(self.undo.undo(1, asked.token), Outcome(REFUSED, undo.R_TOO_LONG))
        gate.set()
        self.wait_free()
        self.assertEqual((self.read(NOTES), len(self.lines())), (b"changed after", lines_before))
        self.assertFalse((self.journal_root / "pc" / "job1-1-now-1.keep").exists())                      # nothing was kept either

    def test_the_bound_tells_its_worker_when_it_has_run_out(self) -> None:
        seen: list[bool] = []
        release = threading.Event()

        def work() -> None:
            release.wait(20)
            seen.append(undo.cancelled())
            try:
                self.undo.ctx.check()
            except undo.TimedOut:
                seen.append(True)

        with self.assertRaises(undo.TimedOut):
            self.undo.ctx.run(work)
        self.assertFalse(undo.cancelled())                                 # not on this thread
        release.set()
        deadline = time.monotonic() + 5
        while len(seen) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(seen, [True, True])


# ---- 4: one Undo at a time ----------------------------------------------------------------------------------------------

class OneAtATimeTests(FixCase):
    limit_s = 0.4

    def test_a_second_undo_while_one_is_stuck_is_busy_at_once_and_free_again_after(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.put(DOCS + "\\other.txt", b"o1")
        self.write_step(2, DOCS + "\\other.txt", b"o2")
        gate = threading.Event()
        self.files.on_call = lambda method, path: gate.wait(20) if method == "read" else None
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_TOO_LONG))
        started = time.monotonic()
        self.assertEqual(self.undo.undo(2), Outcome(REFUSED, undo.R_BUSY))                  # the stuck one still holds it
        self.assertEqual(self.undo.undo_job(), undo.JobUndo(((0, Outcome(REFUSED, undo.R_BUSY)),), -1))
        self.assertLess(time.monotonic() - started, 0.3)                                     # at once, not after the bound
        gate.set()
        self.wait_free()
        self.files.on_call = None
        self.assertEqual(self.undo.undo(2), Outcome(UNDONE))
        self.assertEqual(self.read(DOCS + "\\other.txt"), b"o1")

    def test_two_clicks_at_once_make_one_undo_and_one_busy(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        inside, release = threading.Event(), threading.Event()
        self.files.on_call = lambda method, path: (inside.set(), release.wait(20)) if method == "replace_bytes" else None
        answers: list[Outcome] = []
        self.undo.ctx.limit_s = 10.0
        thread = threading.Thread(target=lambda: answers.append(self.undo.undo(1)))
        thread.start()
        self.assertTrue(inside.wait(10))
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_BUSY))
        self.assertEqual(self.undo.undo_job().stopped, -1)
        release.set()
        thread.join(10)
        self.assertEqual(answers, [Outcome(UNDONE)])
        self.assertEqual(self.read(NOTES), b"old")
        self.assertEqual([line["state"] for line in self.lines() if line["undo"]], ["doing", "undone"])                 # once

    def test_the_gate_is_given_back_when_no_worker_could_start(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("no threads")):
            self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_TOO_LONG))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))


# ---- 5: a move whose item is gone ---------------------------------------------------------------------------------------

class MoveGoneTests(FixCase):
    def test_the_moved_file_gone_and_a_stranger_at_the_old_place_is_never_undone(self) -> None:
        self.put(DOCS + "\\a.txt", b"moved")
        self.move_step(1, DOCS + "\\a.txt", DOCS + "\\b.txt")
        os.unlink(self.fake.real(DOCS + "\\b.txt"))
        self.put(DOCS + "\\a.txt", b"a stranger")
        for outcome in (self.undo.undo(1), self.yes(1)):
            self.assertEqual(outcome, Outcome(REFUSED, fo.R_OCCUPIED))
        self.assertEqual(self.read(DOCS + "\\a.txt"), b"a stranger")

    def test_a_file_that_never_left_is_still_nothing_to_do_even_if_edited(self) -> None:
        self.put(DOCS + "\\a.txt", b"moved")
        before = self.undo.prepare(card(dec.U_MOVE, (DOCS + "\\a.txt", DOCS + "\\b.txt")))
        assert before is not None
        self.undo.begin(1, before)                                         # the command never ran
        with open(self.fake.real(DOCS + "\\a.txt"), "wb") as handle:        # the same file (same id), edited
            handle.write(b"edited by the owner")
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_NOTHING))


# ---- 6, 7, 8: a step it can't read, a number it has used ----------------------------------------------------------------

class JobStepTests(FixCase):
    def test_undo_job_stops_at_a_step_it_cannot_read_and_does_not_say_complete(self) -> None:
        self.put(NOTES, b"zero")
        self.put(DOCS + "\\b.txt", b"b0")
        self.write_step(1, NOTES, b"one")
        self.write_step(2, DOCS + "\\b.txt", b"b1")
        self.put(DOCS + "\\c.txt", b"c0")
        self.write_step(3, DOCS + "\\c.txt", b"c1")
        kept = [line for line in self.lines() if not (line["seq"] == 2 and line["state"] == "doing")]          # step 2's doing line is lost
        self.journal.path.write_text("\n".join(json.dumps(line, separators=(",", ":")) for line in kept) + "\n", "ascii")
        result = self.undo.undo_job()
        self.assertEqual([(seq, outcome.kind, outcome.reason) for seq, outcome in result.results],
                         [(3, UNDONE, ""), (2, REFUSED, undo.R_NO_STEP)])
        self.assertEqual((result.stopped, result.complete), (2, False))
        self.assertEqual((self.read(NOTES), self.read(DOCS + "\\b.txt")), (b"one", b"b1"))                     # step 1 was not reached

    def test_begin_with_a_step_number_the_job_has_used_changes_nothing(self) -> None:
        self.put(NOTES, b"old A")
        self.put(DOCS + "\\b.txt", b"old B")
        before_a = self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,)))
        before_b = self.undo.prepare(card(dec.U_FILE_WRITE, (DOCS + "\\b.txt",)))
        assert before_a is not None and before_b is not None
        self.undo.begin(1, before_a)
        with self.assertRaises(dj.JournalError):
            self.undo.begin(1, before_b)
        self.assertEqual(self.journal.read_kept(1), b"old A")                                                     # A's bytes are still A's
        self.assertEqual(len(self.lines()), 1)

    def test_kept_bytes_alone_make_a_step_number_used(self) -> None:
        self.journal.keep_bytes(4, b"x")
        before = self.undo.prepare(card(dec.U_NEW_ITEM, (ME + "\\n.txt",), "Creates a new file"))
        assert before is not None
        with self.assertRaises(dj.JournalError):
            self.undo.begin(4, before)

    def test_begin_with_a_number_that_cannot_be_read_back_is_a_journal_error_before_any_bytes_are_kept(self) -> None:
        self.put(NOTES, b"old")
        before = self.undo.prepare(card(dec.U_FILE_WRITE, (NOTES,)))
        assert before is not None
        for seq in (0, 10_000, -1, True, 2.5):
            with self.subTest(seq=seq), self.assertRaises(dj.JournalError):
                self.undo.begin(seq, before)                                                  # type: ignore[arg-type]
        self.assertFalse((self.journal_root / "pc").exists() and os.listdir(self.journal_root / "pc"))
        with self.assertRaises(dj.JournalError):
            self.undo.begin(1, Before("other_shape", {}))


# ---- 9: a folder with later edits inside ------------------------------------------------------------------------------

class TreeTests(FixCase):
    def copied_folder(self) -> None:
        self.put(DOCS + "\\Stuff\\a.txt", b"a")
        self.folder(DOCS + "\\Stuff\\sub")
        self.put(DOCS + "\\Stuff\\sub\\b.txt", b"b")
        self.step(1, card(dec.U_COPY, (DOCS + "\\Stuff", ME + "\\Backup\\Stuff"), "Copies a file or folder"),
                  lambda: shutil.copytree(self.fake.real(DOCS + "\\Stuff"), self.fake.real(ME + "\\Backup\\Stuff")))

    def test_an_untouched_copy_goes_whole_without_a_question(self) -> None:
        self.copied_folder()
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))

    def test_an_edit_deep_inside_a_copied_folder_asks(self) -> None:
        self.copied_folder()
        self.put(ME + "\\Backup\\Stuff\\sub\\b.txt", b"the owner's edit")
        self.assertEqual(self.undo.undo(1).kind, ASK)
        self.assertEqual(self.bin.recycled, [])
        self.assertEqual(self.yes(1), Outcome(UNDONE))

    def test_a_file_added_in_a_sub_folder_asks(self) -> None:
        self.copied_folder()
        self.put(ME + "\\Backup\\Stuff\\sub\\new.txt", b"later")
        self.assertEqual(self.undo.undo(1).kind, ASK)

    def test_a_file_swapped_for_another_of_the_same_size_asks(self) -> None:
        self.copied_folder()
        path = self.fake.real(ME + "\\Backup\\Stuff\\a.txt")
        os.unlink(path)
        Path(path).write_bytes(b"z")                                                          # same name, same size, another time
        os.utime(path, (1, 1))
        self.assertEqual(self.undo.undo(1).kind, ASK)

    def test_a_folder_too_big_to_look_through_asks_never_goes_unseen(self) -> None:
        with mock.patch.object(undo, "MAX_TREE", 2):
            self.copied_folder()
            self.assertEqual(self.undo.undo(1).kind, ASK)

    def test_a_made_folder_with_something_put_in_a_sub_folder_asks(self) -> None:
        self.new_folder(1, DOCS + "\\Stuff2")
        self.folder(DOCS + "\\Stuff2\\sub")
        self.assertEqual(self.undo.undo(1).kind, ASK)                                         # the sub folder was not made by the job


# ---- 10: the Bin is given what was checked ---------------------------------------------------------------------------

class BinIdentityTests(FixCase):
    def test_the_identity_given_is_the_one_the_backend_reports(self) -> None:
        self.new_file(1, ME + "\\n.txt")
        given: list[Any] = []
        real_recycle = self.bin.recycle
        self.bin.recycle = lambda path, identity=None: (given.append(identity), real_recycle(path, identity))[1]   # type: ignore[method-assign]
        before = self.fake.identity(ME + "\\n.txt")
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertEqual(given, [before])

    def test_the_identity_of_a_folder_is_the_backends_too(self) -> None:
        self.new_folder(1, DOCS + "\\Stuff2")
        given: list[Any] = []
        real_recycle = self.bin.recycle
        self.bin.recycle = lambda path, identity=None: (given.append(identity), real_recycle(path, identity))[1]   # type: ignore[method-assign]
        before = self.fake.identity(DOCS + "\\Stuff2")
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertEqual((given[0].volume, given[0].file_id, given[0].is_dir), (before.volume, before.file_id, before.is_dir))

    def test_a_file_swapped_after_the_check_does_not_go_to_the_bin(self) -> None:
        self.new_file(1, ME + "\\n.txt")
        real_recycle = self.bin.recycle

        def swapped(path: str, identity: Any = None) -> None:
            os.unlink(self.fake.real(path))
            self.put(path, b"a stranger that is not what the job made")
            real_recycle(path, identity)

        self.bin.recycle = swapped                                                            # type: ignore[method-assign]
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_CHANGED))
        self.assertEqual((self.read(ME + "\\n.txt"), self.bin.recycled), (b"a stranger that is not what the job made", []))


# ---- 11: a made or copied folder is judged like a moved one -------------------------------------------------------------

class FolderPlaceTests(FixCase):
    def test_a_line_naming_a_protected_folder_is_refused_for_a_new_folder_and_a_copy(self) -> None:
        self.folder(ME + "\\Desktop")
        self.new_folder(1, DOCS + "\\Stuff2")
        self.put(DOCS + "\\Stuff\\a.txt", b"a")
        self.step(2, card(dec.U_COPY, (DOCS + "\\Stuff", ME + "\\Backup\\Stuff"), "Copies a file or folder"),
                  lambda: shutil.copytree(self.fake.real(DOCS + "\\Stuff"), self.fake.real(ME + "\\Backup\\Stuff")))
        for seq in (1, 2):
            for place in (DOCS, ME + "\\Desktop", ME):
                with self.subTest(seq=seq, place=place):
                    self.tamper(seq, path=place)
                    for outcome in (self.undo.undo(seq), self.yes(seq)):
                        self.assertEqual(outcome.kind, REFUSED)
                        self.assertTrue(outcome.reason.startswith("closed:"), outcome.reason)
        self.assertEqual(self.bin.recycled, [])
        self.assertTrue(self.there(DOCS) and self.there(ME + "\\Desktop") and self.there(DOCS + "\\Stuff\\a.txt"))

    def test_prepare_will_not_promise_a_new_folder_in_a_protected_place(self) -> None:
        for place in (ME + "\\Pictures", ME + "\\Music", ME + "\\Desktop", ME + "\\Videos"):        # not there yet: the command would make them
            self.assertFalse(self.there(place))
            self.assertIsNone(self.undo.prepare(card(dec.U_NEW_ITEM, (place,), "Creates a new folder")), place)
        self.assertIsNotNone(self.undo.prepare(card(dec.U_NEW_ITEM, (DOCS + "\\Fresh",), "Creates a new folder")))


# ---- 12, 13: what a card shows ----------------------------------------------------------------------------------------

class WhatACardShowsTests(FixCase):
    RUNMRU = "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\RunMRU"
    PARTS = ("Software", "Microsoft", "Windows", "CurrentVersion", "Explorer", "RunMRU")

    def test_a_key_the_look_tool_shows_by_name_only_shows_no_value_on_a_card_or_an_ask(self) -> None:
        for number, (key, parts) in enumerate(((self.RUNMRU, self.PARTS), ("HKCU\\Software\\Microsoft\\Internet Explorer\\TypedURLs",
                                                                           ("Software", "Microsoft", "Internet Explorer", "TypedURLs"))), 1):
            with self.subTest(key=key):
                self.registry.put(parts, "a", "string", "https://example.test/private-page")
                card_ = card(dec.U_REGISTRY_SET, (f"{key}::a",))
                before = self.undo.prepare(card_)
                assert before is not None
                self.assertNotIn("example.test", self.undo.line(before))
                self.assertIn("doesn't show", self.undo.line(before))
                self.step(number, card_, lambda: self.registry.put(parts, "a", "string", "https://example.test/other"))
                self.registry.put(parts, "a", "string", "https://example.test/third")
                asked = self.undo.undo(number)
                self.assertEqual((asked.kind, asked.now, asked.back), (ASK, undo.NOT_SHOWN, undo.NOT_SHOWN))

    def test_a_value_in_an_ordinary_key_is_still_shown(self) -> None:
        self.registry.put(PARTS, "Flag", "string", "plain words")
        before = self.undo.prepare(card(dec.U_REGISTRY_SET, (f"{KEY}::Flag",)))
        assert before is not None
        self.assertEqual(self.undo.line(before), "Undo: puts it back to plain words.")

    def test_a_name_with_a_trailing_space_is_its_own_value_not_the_default_one(self) -> None:
        self.registry.put(PARTS, "", "string", "the default")
        self.registry.put(PARTS, "(default) ", "string", "named")
        self.step(1, card(dec.U_REGISTRY_SET, (f"{KEY}::(default) ",)),
                  lambda: self.registry.put(PARTS, "(default) ", "string", "named, changed"))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertEqual((self.registry.get(PARTS, "(default) "), self.registry.get(PARTS, "")),
                         (RegData("string", "named"), RegData("string", "the default")))
        self.assertEqual(undo._value_name("(default)"), "")
        self.assertEqual(undo._value_name("(DEFAULT)"), "")
        for other in ("(default) ", " (default)", "default", ""):
            self.assertEqual(undo._value_name(other), other)

    def test_an_empty_name_is_not_promised_and_a_line_for_one_never_raises(self) -> None:
        self.registry.put(PARTS, "", "string", "the default")
        self.assertIsNone(self.undo.prepare(card(dec.U_REGISTRY_SET, (f"{KEY}::",))))
        for shape in (dec.U_REGISTRY_SET, dec.U_REGISTRY_REMOVE):
            for there in (True, False):
                before = Before(shape, {"key": KEY, "name": "", "there": there, "key_there": there}, undo.encode_value(RegData("string", "x")))
                self.assertIsInstance(self.undo.line(before), str)
        self.assertEqual(self.undo.line(Before("no_such_shape", {})), "Can't be undone.")
        self.assertEqual(self.undo.settle(Before("no_such_shape", {})), {})


# ---- 14: the owner's yes is tied to what he was shown ------------------------------------------------------------------

class YesTokenTests(FixCase):
    def test_a_yes_that_is_not_the_token_is_a_new_ask(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.put(NOTES, b"the owner changed it")
        asked = self.undo.undo(1)
        self.assertEqual(asked.kind, ASK)
        self.assertEqual(len(asked.token), 16)
        for wrong in (True, "", "x", asked.token[:-1], None):
            with self.subTest(confirm=wrong):
                again = self.undo.undo(1, wrong)                                              # type: ignore[arg-type]
                self.assertEqual((again.kind, again.token), (ASK, asked.token))
        self.assertEqual(self.read(NOTES), b"the owner changed it")
        self.assertEqual(self.undo.undo(1, asked.token), Outcome(UNDONE))

    def test_a_file_that_changed_again_after_the_ask_asks_again_with_another_token(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.put(NOTES, b"first change")
        asked = self.undo.undo(1)
        self.put(NOTES, b"second change, after he was asked")
        again = self.undo.undo(1, asked.token)
        self.assertEqual(again.kind, ASK)
        self.assertNotEqual(again.token, asked.token)
        self.assertEqual(self.read(NOTES), b"second change, after he was asked")
        self.assertEqual(self.undo.undo(1, again.token), Outcome(UNDONE))
        self.assertEqual(self.journal.read_kept(1, now=1), b"second change, after he was asked")

    def test_a_registry_value_that_changed_again_asks_again(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.step(1, card(dec.U_REGISTRY_SET, (f"{KEY}::Flag",)), lambda: self.registry.put(PARTS, "Flag", "dword", 0))
        self.registry.put(PARTS, "Flag", "dword", 5)
        asked = self.undo.undo(1)
        self.registry.put(PARTS, "Flag", "dword", 6)
        again = self.undo.undo(1, asked.token)
        self.assertEqual((again.kind, again.token == asked.token), (ASK, False))
        self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 6))
        self.assertEqual(self.undo.undo(1, again.token), Outcome(UNDONE))

    def test_a_made_item_that_changed_after_the_ask_asks_again(self) -> None:
        self.new_file(1, ME + "\\n.txt")
        self.put(ME + "\\n.txt", b"the owner's own words")
        asked = self.undo.undo(1)
        self.put(ME + "\\n.txt", b"other words, later")
        again = self.undo.undo(1, asked.token)
        self.assertEqual((again.kind, again.token == asked.token), (ASK, False))
        self.assertEqual(self.bin.recycled, [])
        self.assertEqual(self.undo.undo(1, again.token), Outcome(UNDONE))

    def test_a_moved_item_that_changed_after_the_ask_asks_again(self) -> None:
        self.put(DOCS + "\\a.txt", b"moved")
        self.move_step(1, DOCS + "\\a.txt", DOCS + "\\b.txt")
        self.put(DOCS + "\\b.txt", b"changed once")
        asked = self.undo.undo(1)
        self.put(DOCS + "\\b.txt", b"changed twice, and longer")
        again = self.undo.undo(1, asked.token)
        self.assertEqual((again.kind, again.token == asked.token), (ASK, False))
        self.assertTrue(self.there(DOCS + "\\b.txt"))
        self.assertEqual(self.undo.undo(1, again.token), Outcome(UNDONE))

    def test_an_ask_changes_nothing_and_the_token_never_shows_what_is_there(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.put(NOTES, b"SENTINEL-CONTENT")
        lines = len(self.lines())
        asked = self.undo.undo(1)
        self.assertEqual(len(self.lines()), lines)
        self.assertNotIn("SENTINEL", repr(asked) + asked.token)

    def test_undo_job_goes_on_only_with_the_tokens_of_the_asks(self) -> None:
        self.put(NOTES, b"zero")
        self.put(DOCS + "\\b.txt", b"b0")
        self.write_step(1, NOTES, b"one")
        self.write_step(2, DOCS + "\\b.txt", b"b1")
        self.put(DOCS + "\\b.txt", b"changed")
        asked = self.undo.undo_job()
        self.assertEqual((asked.stopped, asked.results[-1][1].kind), (2, ASK))
        for wrong in ({2: "nope"}, {2: True}, {1: asked.results[-1][1].token}, ()):
            with self.subTest(confirmed=wrong):
                self.assertEqual(self.undo.undo_job(wrong).stopped, 2)                         # type: ignore[arg-type]
        self.assertEqual(self.read(DOCS + "\\b.txt"), b"changed")
        done = self.undo.undo_job({2: asked.results[-1][1].token})
        self.assertEqual((done.complete, [seq for seq, _ in done.results]), (True, [2, 1]))


# ---- 15: the place guards ----------------------------------------------------------------------------------------------

class PlaceGuardTests(FixCase):
    """A journal path the policy lets through - because it judges what the text really means - but that is not the place the
    journal says: Undo refuses it (R_NOT_PLACE) instead of working on a place it did not judge."""

    def test_a_file_path_that_is_spelled_another_way_is_refused(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        for spelled in (DOCS + "\\..\\notes.txt", ME + "\\.\\notes.txt", ME + "\\DOCUME~1\\..\\notes.txt"):
            with self.subTest(path=spelled):
                self.tamper(1, path=spelled)
                for outcome in (self.undo.undo(1), self.yes(1)):
                    self.assertEqual(outcome, Outcome(REFUSED, undo.R_NOT_PLACE))
                self.assertEqual(self.read(NOTES), b"new")

    def test_a_made_item_path_that_is_spelled_another_way_is_refused(self) -> None:
        self.new_file(1, ME + "\\n.txt")
        self.new_folder(2, DOCS + "\\Stuff2")
        for seq, spelled in ((1, DOCS + "\\..\\n.txt"), (2, DOCS + "\\Stuff\\..\\Stuff2")):
            with self.subTest(path=spelled):
                self.tamper(seq, path=spelled)
                for outcome in (self.undo.undo(seq), self.yes(seq)):
                    self.assertEqual(outcome, Outcome(REFUSED, undo.R_NOT_PLACE))
        self.assertEqual(self.bin.recycled, [])

    def test_both_places_of_a_move_are_checked(self) -> None:
        self.put(DOCS + "\\a.txt", b"moved")
        self.move_step(1, DOCS + "\\a.txt", DOCS + "\\b.txt")
        for field, spelled in (("src", DOCS + "\\Stuff\\..\\a.txt"), ("dst", DOCS + "\\Stuff\\..\\b.txt")):
            with self.subTest(field=field):
                self.tamper(1, **{field: spelled})
                for outcome in (self.undo.undo(1), self.yes(1)):
                    self.assertEqual(outcome, Outcome(REFUSED, undo.R_NOT_PLACE))
                self.assertEqual(self.read(DOCS + "\\b.txt"), b"moved")

    def test_a_registry_key_spelled_another_way_is_refused(self) -> None:
        self.registry.put(PARTS, "Flag", "dword", 1)
        self.step(1, card(dec.U_REGISTRY_SET, (f"{KEY}::Flag",)), lambda: self.registry.put(PARTS, "Flag", "dword", 0))
        for spelled in ("HKCU:\\Software\\Test", "HKEY_CURRENT_USER\\Software\\Test", "Registry::HKCU\\Software\\Test"):
            with self.subTest(key=spelled):
                self.tamper(1, key=spelled)
                for outcome in (self.undo.undo(1), self.yes(1)):
                    self.assertEqual(outcome, Outcome(REFUSED, undo.R_NOT_PLACE))
                self.assertEqual(self.registry.get(PARTS, "Flag"), RegData("dword", 0))

    def test_a_folder_flag_that_is_changed_is_judged_as_what_the_item_really_is(self) -> None:
        self.new_folder(1, DOCS + "\\tool.ps1")                                              # a folder may be named so; a file may not
        self.tamper(1, dir=False)
        for outcome in (self.undo.undo(1), self.yes(1)):
            self.assertEqual(outcome.kind, REFUSED)
            self.assertTrue(outcome.reason.startswith("closed:"), outcome.reason)
        self.assertEqual(self.bin.recycled, [])
        self.tamper(1, dir=True)
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))

    def test_a_move_line_whose_facts_are_not_facts_is_a_bad_line(self) -> None:
        self.put(DOCS + "\\a.txt", b"moved")
        self.move_step(1, DOCS + "\\a.txt", DOCS + "\\b.txt")
        for field, value in (("dir", "yes"), ("dir", 1), ("vol", "1"), ("vol", True), ("fid", "x"), ("size", "9"), ("mtime", "a")):
            with self.subTest(field=field):
                self.tamper(1, **{field: value})
                self.assertEqual(self.yes(1), Outcome(REFUSED, undo.R_BAD_LINE))
        self.assertEqual(self.read(DOCS + "\\b.txt"), b"moved")

    def test_a_place_that_is_the_same_but_for_its_case_is_the_same_place(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.tamper(1, path=NOTES.upper())
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))


# ---- 16, 17: the journal inside the bound; nothing raises ----------------------------------------------------------------

class JournalBoundTests(FixCase):
    limit_s = 0.4

    def test_a_journal_read_that_hangs_is_bounded(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        gate = threading.Event()
        real_read = pj.PcJournal.read
        with mock.patch.object(pj.PcJournal, "read", lambda journal: (gate.wait(20), real_read(journal))[1]):
            started = time.monotonic()
            self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_TOO_LONG))
            self.assertLess(time.monotonic() - started, 3.0)
            self.assertEqual(self.undo.undo_job().stopped, -1)                                  # busy: the stuck read still holds it
        gate.set()
        self.wait_free()

    def test_the_closing_line_of_an_undo_that_hangs_is_bounded_too(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        gate = threading.Event()
        real_append = pj.PcJournal.append

        def append(journal: pj.PcJournal, record: pj.PcRecord) -> pj.PcRecord:
            if record.state == pj.UNDONE:
                gate.wait(20)
            return real_append(journal, record)

        with mock.patch.object(pj.PcJournal, "append", append):
            started = time.monotonic()
            self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_TOO_LONG))
            self.assertLess(time.monotonic() - started, 3.0)
            gate.set()
            self.wait_free()

    def test_a_journal_over_16_mb_is_refused_as_a_journal_and_not_read(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        with open(self.journal.path, "ab") as handle:
            handle.write(b"\n" + b" " * (pj.MAX_JOURNAL + 1))
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_JOURNAL))
        self.assertEqual(self.undo.undo_job(), undo.JobUndo(((0, Outcome(REFUSED, fo.R_JOURNAL)),), -1))
        self.assertEqual(self.read(NOTES), b"new")

    def test_a_journal_that_cannot_be_opened_is_refused_never_raised(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        real_open = open

        def locked(name: Any, *args: Any, **kwargs: Any) -> Any:
            if str(name).endswith("job1.jsonl"):
                raise PermissionError(13, "locked")
            return real_open(name, *args, **kwargs)

        with mock.patch("builtins.open", locked):
            self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_JOURNAL))
            self.assertEqual(self.undo.undo_job().results[0][1], Outcome(REFUSED, fo.R_JOURNAL))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))

    def test_what_a_card_calls_never_raises(self) -> None:
        odd = Before("set_registry_value", {"key": 5, "name": None, "there": "yes"}, b"\xff")
        self.assertIsInstance(self.undo.line(odd), str)
        self.assertEqual(self.undo.settle(odd), {})
        self.assertEqual(self.undo.settle(Before("write_file", {})), {})
        self.assertEqual(self.undo.line(Before("write_file", {"size": "big"})), "Undo: puts the file back as it was (its old content).")


# ---- 19: a retry keeps the first copy ---------------------------------------------------------------------------------------

class EveryAttemptTests(FixCase):
    def test_a_refused_attempt_then_another_keep_one_copy_each(self) -> None:
        self.put(NOTES, b"old")
        self.write_step(1, NOTES, b"new")
        self.put(NOTES, b"first change")
        asked = self.undo.undo(1)
        self.files.fail_replace = OSError(errno.ENOSPC, "full")
        self.assertEqual(self.undo.undo(1, asked.token), Outcome(REFUSED, fo.R_DISK_FULL))             # the copy is kept, the write fails
        self.put(NOTES, b"second change, between the attempts")
        self.files.fail_replace = None
        again = self.undo.undo(1)
        self.assertEqual(self.undo.undo(1, again.token), Outcome(UNDONE))
        self.assertEqual((self.journal.read_kept(1, now=1), self.journal.read_kept(1, now=2)),
                         (b"first change", b"second change, between the attempts"))


# ==========================================================================================================================
# policy.judge_write: the policy's own write rules, for the places Undo reads from a journal
# ==========================================================================================================================

# ==========================================================================================================================
# The recycle tool's step (BRIEF pc-6 item 4, built in pc-7)
# ==========================================================================================================================

class RecycleTests(FixCase):
    """What Jarvis's own recycle tool moves to the Recycle Bin: judged by the policy's write rules and the bin's checks, identity taken
    when the card is made and passed to the bin, undone from the bin, never over anything new."""

    def things(self, count: int = 2) -> tuple[str, ...]:
        paths = tuple(f"{DOCS}\\gone{number}.txt" for number in range(1, count + 1))
        for number, path in enumerate(paths, 1):
            self.put(path, f"content {number}".encode())
        return paths

    def prepare(self, *paths: str) -> Before | None:
        return self.undo.prepare(card(dec.U_RECYCLE, tuple(paths), "Moves items to the Recycle Bin"))

    def recycle_step(self, seq: int, *paths: str) -> tuple[Before, int, str]:
        before = self.prepare(*paths)
        assert before is not None
        self.undo.begin(seq, before)
        moved, why = self.undo.recycle(before)
        self.undo.end(seq, before, not why, self.undo.settle(before), why)
        return before, moved, why

    def test_files_and_a_folder_go_to_the_bin_and_come_back_byte_for_byte(self) -> None:
        data = {DOCS + "\\a.dat": os.urandom(5000), DOCS + "\\b.txt": b"", DOCS + "\\Stuff\\inner.txt": b"inside\r\n"}
        for path, content in data.items():
            self.put(path, content)
        before, moved, why = self.recycle_step(1, DOCS + "\\a.dat", DOCS + "\\b.txt", DOCS + "\\Stuff")
        self.assertEqual((moved, why), (3, ""))
        self.assertEqual(before.shape, dec.U_RECYCLE)
        self.assertEqual(self.undo.line(before), "Undo: takes all 3 back out of the Recycle Bin.")
        self.assertEqual(self.bin.recycled, [DOCS + "\\a.dat", DOCS + "\\b.txt", DOCS + "\\Stuff"])
        self.assertEqual(self.bin.nuked, [])
        self.assertFalse(any(self.there(path) for path in (DOCS + "\\a.dat", DOCS + "\\b.txt", DOCS + "\\Stuff")))
        self.assertEqual(self.journal.items()[1].state, "done")
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        for path, content in data.items():
            self.assertEqual(self.read(path), content)
        self.assertEqual(self.state(1), "undone")
        self.assertEqual(self.bin.binned, [])

    def test_one_path_has_its_own_words(self) -> None:
        (path,) = self.things(1)
        before = self.prepare(path)
        assert before is not None
        self.assertEqual(self.undo.line(before), "Undo: takes it back out of the Recycle Bin.")
        self.assertEqual(undo.recycle_paths(before), (path,))
        self.assertEqual(before.data["n"], 1)

    def test_twenty_paths_are_one_step_and_twenty_one_are_none(self) -> None:
        paths = self.things(20)
        before, moved, _why = self.recycle_step(1, *paths)
        self.assertEqual((moved, len(undo.recycle_paths(before))), (20, 20))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertTrue(all(self.there(path) for path in paths))
        self.assertIsNone(self.prepare(*paths, DOCS + "\\one-more.txt"))
        self.assertIsNone(self.prepare())

    def test_one_bad_path_is_no_step_at_all(self) -> None:
        (good,) = self.things(1)
        self.put("C:\\Windows\\x.txt", b"x")
        self.put(ME + "\\AppData\\Roaming\\Claude\\a.txt", b"x")
        self.put("C:\\JarvisApp\\data.txt", b"x")
        self.put(ME + "\\.ssh\\id.txt", b"x")
        self.put(ME + "\\run.ps1", b"x")
        self.put(ME + "\\.env", b"x")
        for bad in ("C:\\Windows\\x.txt", ME + "\\AppData\\Roaming\\Claude\\a.txt", "C:\\JarvisApp\\data.txt", ME + "\\.ssh\\id.txt",
                    ME + "\\run.ps1", ME + "\\.env", "relative.txt", DOCS + "\\not-there.txt", DOCS + "\\*", "C:\\", ME, DOCS, ME + "\\Desktop"):
            with self.subTest(bad=bad):
                self.assertIsNone(self.prepare(good, bad))
                self.assertIsNone(self.prepare(bad, good))
        self.assertIsNotNone(self.prepare(good))
        self.assertEqual((self.bin.calls and [c for c in self.bin.calls if c[0] == "recycle_item"]), [])

    def test_the_same_item_twice_or_something_and_what_is_in_it_is_no_step(self) -> None:
        (path,) = self.things(1)
        self.put(DOCS + "\\Stuff\\inner.txt", b"x")
        self.assertIsNone(self.prepare(path, path.upper()))
        self.assertIsNone(self.prepare(DOCS + "\\Stuff", DOCS + "\\Stuff\\inner.txt"))
        self.assertIsNone(self.prepare(DOCS + "\\Stuff\\inner.txt", DOCS + "\\Stuff"))
        self.assertIsNotNone(self.prepare(DOCS + "\\Stuff", path))

    def test_the_bin_that_would_not_take_it_makes_it_no_step(self) -> None:
        paths = self.things(2)
        self.bin.states["C:\\"] = recycle.BinState(False)                       # the bin is off for that drive
        self.assertIsNone(self.prepare(*paths))
        self.bin.states["C:\\"] = recycle.BinState(True, None)                  # its size is not known
        self.assertIsNone(self.prepare(*paths))
        self.bin.states["C:\\"] = recycle.BinState(True, 5, 0, 0)               # no room for these
        self.assertIsNone(self.prepare(*paths))
        self.bin.states.clear()
        self.fake.set_drive("C:\\", 2)                                          # a removable drive (DRIVE_REMOVABLE) has no bin
        self.assertIsNone(self.prepare(*paths))

    def test_a_link_or_a_hard_link_is_no_step(self) -> None:
        (path,) = self.things(1)
        os.link(self.fake.real(path), self.fake.real(DOCS + "\\other-name.txt"))
        self.assertIsNone(self.prepare(path))
        self.fake.junction(DOCS + "\\jlink", DOCS + "\\Stuff")
        self.addCleanup(lambda: os.path.isjunction(self.fake.real(DOCS + "\\jlink")) and os.rmdir(self.fake.real(DOCS + "\\jlink")))
        self.assertIsNone(self.prepare(DOCS + "\\jlink"))

    def test_what_goes_to_the_bin_is_what_the_card_was_made_for(self) -> None:
        """A swap while the card waits: the identity taken then is the one passed to the bin, which refuses another item."""
        paths = self.things(2)
        before = self.prepare(*paths)
        assert before is not None
        given: list[Any] = []
        real_recycle = self.bin.recycle
        self.bin.recycle = lambda path, identity=None: (given.append(identity), real_recycle(path, identity))[1]   # type: ignore[method-assign]
        os.unlink(self.fake.real(paths[1]))
        self.put(paths[1], b"a stranger, made after the card")
        self.undo.begin(1, before)
        moved, why = self.undo.recycle(before)
        self.assertEqual((moved, why), (1, fo.R_CHANGED))                      # the first went; the stranger did not
        card_own = [each.identity() for each in undo.decode_items(before.kept or b"") or []]
        self.assertEqual(len(given), 2)
        self.assertTrue(all(one.same_item(two) and (one.volume, one.file_id, one.size, one.mtime_ns) == (two.volume, two.file_id, two.size, two.mtime_ns)
                            for one, two in zip(given, card_own)))                          # the card's own, both
        self.assertEqual(self.read(paths[1]), b"a stranger, made after the card")
        self.assertEqual(self.bin.recycled, [paths[0]])

    def test_the_identity_is_the_backends_own(self) -> None:
        (path,) = self.things(1)
        was = self.fake.identity(path)
        before = self.prepare(path)
        assert before is not None
        item = undo.decode_items(before.kept or b"")[0]                         # type: ignore[index]
        given = item.identity()
        self.assertEqual((given.volume, given.file_id, given.size, given.mtime_ns, given.is_dir),
                         (was.volume, was.file_id, was.size, was.mtime_ns, was.is_dir))

    def test_a_job_that_stops_halfway_is_undone_for_what_was_moved(self) -> None:
        paths = self.things(3)
        before = self.prepare(*paths)
        assert before is not None
        self.undo.begin(1, before)
        real_recycle = self.bin.recycle

        def second_refused(path: str, identity: Any = None) -> None:
            if path == paths[1]:
                raise fo.RecycleUnavailable(fo.R_BIN_FULL)
            real_recycle(path, identity)

        self.bin.recycle = second_refused                                      # type: ignore[method-assign]
        self.assertEqual(self.undo.recycle(before), (1, fo.R_BIN_FULL))        # the batch stops at the first the bin will not take
        self.undo.end(1, before, False, self.undo.settle(before), fo.R_BIN_FULL)
        self.assertEqual(self.journal.items()[1].state, "failed")
        self.assertEqual([self.there(path) for path in paths], [False, True, True])
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertTrue(all(self.there(path) for path in paths))

    def test_undo_never_goes_over_something_new_in_the_old_place(self) -> None:
        paths = self.things(2)
        self.recycle_step(1, *paths)
        self.put(paths[0], b"a new file of the owner's, same name")
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_OCCUPIED))
        self.assertEqual(self.undo.undo(1, "anything"), Outcome(REFUSED, fo.R_OCCUPIED))          # no yes goes over it
        self.assertEqual(self.read(paths[0]), b"a new file of the owner's, same name")
        self.assertFalse(self.there(paths[1]))                                                   # nothing was restored either
        self.assertEqual(self.state(1), "undo_refused")
        os.unlink(self.fake.real(paths[0]))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))                                     # and it can be tried again

    def test_a_bin_that_was_emptied_or_a_folder_that_is_gone_is_a_refusal(self) -> None:
        paths = self.things(2)
        self.recycle_step(1, *paths)
        self.bin.clear_bin()
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_BIN_EMPTIED))
        self.assertFalse(any(self.there(path) for path in paths))
        paths = tuple(DOCS + f"\\Stuff\\later{number}.txt" for number in (1, 2))
        for path in paths:
            self.put(path, b"x")
        self.recycle_step(2, *paths)
        shutil.rmtree(self.fake.real(DOCS + "\\Stuff"))
        self.assertEqual(self.undo.undo(2), Outcome(REFUSED, fo.R_OLD_PLACE_GONE))

    def test_a_bin_that_does_not_restore_is_a_refusal_and_it_can_be_tried_again(self) -> None:
        paths = self.things(2)
        self.recycle_step(1, *paths)
        self.bin.restore_fails = True
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_NOT_RESTORED))
        self.bin.restore_fails = False
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertTrue(all(self.there(path) for path in paths))

    def test_a_stop_test_is_looked_at_before_every_path(self) -> None:
        paths = self.things(4)
        before = self.prepare(*paths)
        assert before is not None
        self.undo.begin(1, before)
        calls: list[int] = []
        self.assertEqual(self.undo.recycle(before, lambda: calls.append(1) or len(calls) > 2), (2, undo.R_STOPPED))
        self.assertEqual(self.bin.recycled, list(paths[:2]))
        self.assertTrue(self.there(paths[2]) and self.there(paths[3]))

    def test_a_stop_test_that_breaks_stops_the_batch(self) -> None:
        paths = self.things(2)
        before = self.prepare(*paths)
        assert before is not None
        self.undo.begin(1, before)
        self.assertEqual(self.undo.recycle(before, lambda: 1 / 0), (0, undo.R_STOPPED))
        self.assertEqual(self.bin.recycled, [])

    def test_the_move_says_when_its_worker_really_ends_and_a_late_call_is_void(self) -> None:
        paths = self.things(2)
        self.undo = self.make_undo(limit_s=0.4)
        before = self.prepare(*paths)
        assert before is not None
        self.undo.begin(1, before)
        gate, inside = threading.Event(), threading.Event()
        self.addCleanup(gate.set)
        real = self.bin.recycle

        def stuck(path: str, identity: Any = None) -> Any:
            inside.set()
            gate.wait(10)
            return real(path, identity)

        self.bin.recycle = stuck                                                    # type: ignore[method-assign]
        move = undo.Move()
        ended: list[int] = []
        self.assertEqual(self.undo.recycle(before, None, move), (0, undo.R_TOO_LONG))
        self.assertTrue(inside.is_set())
        self.assertFalse(move.over.is_set())                                        # the return was not the worker's end
        move.when_over(lambda: ended.append(1))
        time.sleep(0.1)
        self.assertEqual(ended, [])
        gate.set()
        self.assertTrue(move.over.wait(5))
        deadline = time.monotonic() + 5
        while not ended and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(ended, [1])
        self.assertEqual((self.bin.recycled, self.there(paths[0]), self.there(paths[1])), ([], True, True))      # the late call refused
        move.when_over(lambda: ended.append(2))                                     # already over: it runs at once
        time.sleep(0.2)
        self.assertEqual(ended, [1, 2])

    def test_a_move_whose_place_never_came_is_over_at_once(self) -> None:
        paths = self.things(1)
        self.undo = self.make_undo(limit_s=0.3)
        before = self.prepare(*paths)
        assert before is not None
        gate = threading.Event()
        self.addCleanup(gate.set)
        hold_places(self.undo.ctx, gate)
        time.sleep(0.05)
        move = undo.Move()
        self.assertEqual(self.undo.recycle(before, None, move), (0, undo.R_TOO_LONG))
        self.assertTrue(move.over.is_set())                                         # no worker was ever started: nothing to wait for
        self.assertEqual(self.bin.recycled, [])

    def test_a_folder_the_bins_walk_refuses_is_no_step_and_the_whole_batch_is_refused(self) -> None:
        (path,) = self.things(1)
        for marker, is_dir in ((".git", True), ("node_modules", True), (".env", False), (".ssh", True), ("id_rsa", False)):
            with self.subTest(marker=marker):
                self.folder(DOCS + "\\Proj")
                self.put(DOCS + "\\Proj\\x.txt", b"x")
                (self.folder if is_dir else self.put)(DOCS + "\\Proj\\" + marker)
                self.assertIsNone(self.prepare(path, DOCS + "\\Proj"))
                self.assertIsNone(self.prepare(DOCS + "\\Proj"))
                shutil.rmtree(self.fake.real(DOCS + "\\Proj"))
        self.assertEqual(self.bin.asked_to_bin(), [])
        self.assertIsNotNone(self.prepare(path))

    def test_a_folder_holding_a_link_is_no_step(self) -> None:
        (path,) = self.things(1)
        self.folder(DOCS + "\\Proj")
        self.fake.junction(DOCS + "\\Proj\\lnk", ME + "\\Backup")
        self.addCleanup(lambda: os.path.isjunction(self.fake.real(DOCS + "\\Proj\\lnk")) and os.rmdir(self.fake.real(DOCS + "\\Proj\\lnk")))
        self.assertIsNone(self.prepare(path, DOCS + "\\Proj"))

    def test_the_bins_look_is_the_walk_the_click_makes(self) -> None:
        (path,) = self.things(1)
        self.assertEqual(self.bin.look(path), "")
        self.folder(DOCS + "\\Proj")
        self.folder(DOCS + "\\Proj\\.git")
        self.assertEqual(self.bin.look(DOCS + "\\Proj"), "holds_code")
        self.assertEqual(self.prepare(DOCS + "\\Proj"), None)

    def test_the_bins_room_is_checked_for_the_whole_batch(self) -> None:
        paths = self.things(2)                                                      # 9 bytes each
        self.bin.states["C:\\"] = recycle.BinState(True, 12, 0, 0)                 # room for one, not for both
        self.assertIsNotNone(self.prepare(paths[0]))
        self.assertIsNotNone(self.prepare(paths[1]))
        self.assertIsNone(self.prepare(*paths))
        self.bin.states["C:\\"] = recycle.BinState(True, 18, 0, 0)
        self.assertIsNotNone(self.prepare(*paths))

    def test_a_file_added_or_changed_inside_a_folder_changes_what_was_saved(self) -> None:
        self.folder(DOCS + "\\Proj")
        self.folder(DOCS + "\\Proj\\x")
        self.put(DOCS + "\\Proj\\x\\deep.txt", b"deep")
        first = self.prepare(DOCS + "\\Proj")
        assert first is not None
        self.assertEqual(self.prepare(DOCS + "\\Proj"), first)                      # nothing changed: the same
        self.put(DOCS + "\\Proj\\x\\new.docx", b"N" * 100)
        added = self.prepare(DOCS + "\\Proj")
        self.assertNotEqual(added, first)
        self.put(DOCS + "\\Proj\\x\\deep.txt", b"deeper than before")
        self.assertNotEqual(self.prepare(DOCS + "\\Proj"), added)

    def test_a_step_the_bin_called_not_recycled_says_it_may_be_gone_for_good(self) -> None:
        (path,) = self.things(1)
        self.bin.nuke = True                                                        # the shell finished the delete with no new bin item
        _before, moved, why = self.recycle_step(1, path)
        self.assertEqual((moved, why), (0, fo.R_NOT_RECYCLED))
        self.assertFalse(self.there(path))
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_GONE))
        self.assertEqual(self.journal.items()[1].last.reason, undo.R_GONE)

    def test_a_bin_that_says_it_restored_but_the_item_is_not_there_is_not_taken_at_its_word(self) -> None:
        paths = self.things(2)
        self.recycle_step(1, *paths)
        with mock.patch.object(self.bin, "restore", lambda entry, original: None):          # a restore that did nothing, silently
            self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_NOT_RESTORED))
        self.assertFalse(any(self.there(path) for path in paths))
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))
        self.assertTrue(all(self.there(path) for path in paths))

    def test_half_undone_goes_on_with_the_rest(self) -> None:
        paths = self.things(3)
        self.recycle_step(1, *paths)
        real_restore = self.bin.restore
        seen: list[str] = []

        def restore(entry: Any, original: str) -> None:
            seen.append(original)
            if len(seen) == 2:
                raise OSError(errno.EACCES, "in use")
            real_restore(entry, original)

        self.bin.restore = restore                                             # type: ignore[method-assign]
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, fo.R_ACCESS))
        self.assertEqual([self.there(path) for path in paths], [False, False, True])        # newest first
        self.bin.restore = real_restore                                        # type: ignore[method-assign]
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))                    # the one that is back is "there already"
        self.assertTrue(all(self.there(path) for path in paths))

    def test_a_job_that_died_between_doing_and_done_asks_and_then_puts_back_what_is_in_the_bin(self) -> None:
        paths = self.things(2)
        before = self.prepare(*paths)
        assert before is not None
        self.undo.begin(1, before)
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE, undo.R_NOTHING))   # nothing was moved: it is all there
        self.undo.begin(2, before)
        self.bin.recycle(paths[0], self.fake.identity(paths[0]))               # the bin took one, then the job died: no "done"
        asked = self.undo.undo(2)
        self.assertEqual((asked.kind, asked.now, asked.back), (ASK, "1 of 2 may be in the Recycle Bin", "takes them back out of the Recycle Bin"))
        self.assertFalse(self.there(paths[0]))
        self.assertEqual(self.yes(2), Outcome(UNDONE))
        self.assertTrue(all(self.there(path) for path in paths))

    def test_the_yes_counts_only_for_what_was_asked(self) -> None:
        paths = self.things(2)
        before = self.prepare(*paths)
        assert before is not None
        self.undo.begin(1, before)
        self.bin.recycle(paths[0], self.fake.identity(paths[0]))
        asked = self.undo.undo(1)
        self.bin.recycle(paths[1], self.fake.identity(paths[1]))                # what is in the bin has changed since he was asked
        again = self.undo.undo(1, asked.token)
        self.assertEqual(again.kind, ASK)
        self.assertNotEqual(again.token, asked.token)
        self.assertFalse(self.there(paths[0]))

    def test_it_works_from_the_journal_alone_after_a_restart(self) -> None:
        paths = self.things(2)
        self.recycle_step(1, *paths)
        again = self.make_undo()                                                # a new process: nothing but the journal folder
        self.assertEqual(again.undo(1), Outcome(UNDONE))
        self.assertTrue(all(self.there(path) for path in paths))

    def test_a_job_with_other_steps_is_put_back_newest_first(self) -> None:
        (path,) = self.things(1)
        self.put(NOTES, b"zero")
        self.step(1, card(dec.U_FILE_WRITE, (NOTES,)), lambda: self.put(NOTES, b"one"))
        self.recycle_step(2, path)
        result = self.undo.undo_job()
        self.assertEqual((result.complete, [(seq, outcome.kind) for seq, outcome in result.results]), (True, [(2, UNDONE), (1, UNDONE)]))
        self.assertEqual((self.read(NOTES), self.there(path)), (b"zero", True))

    def test_a_journal_line_that_names_another_place_is_judged_again_and_refused(self) -> None:
        paths = self.things(2)
        self.recycle_step(1, *paths)
        lines = self.journal_root / "pc"
        kept = next(lines.glob("job1-1.keep"))
        for place in ("C:\\Windows\\x.txt", ME + "\\AppData\\Roaming\\Claude\\a.txt", "C:\\JarvisApp\\data.txt", ME + "\\run.ps1", "relative.txt",
                      DOCS, ME):
            with self.subTest(place=place):
                text = json.loads(kept.read_bytes())
                text[0]["p"], text[0]["d"] = place, place in (DOCS, ME)                # (the folders: as a forged line would say)
                tampered = json.dumps(text, sort_keys=True, separators=(",", ":")).encode("ascii")
                kept.write_bytes(tampered)
                self.tamper(1, kept=undo.sha(tampered))                          # the line and the bytes agree: only the policy is left
                for outcome in (self.undo.undo(1), self.yes(1)):
                    self.assertEqual(outcome.kind, REFUSED)
                    self.assertTrue(outcome.reason.startswith("closed:"), outcome.reason)
        self.assertEqual(self.bin.calls.count(("restore_entry", "C:\\Windows\\x.txt")), 0)

    def test_the_bytes_kept_are_the_ones_saved(self) -> None:
        paths = self.things(2)
        self.recycle_step(1, *paths)
        kept = self.journal_root / "pc" / "job1-1.keep"
        good = kept.read_bytes()
        kept.write_bytes(good.replace(b"gone1", b"gone9"))
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_SAVED_CHANGED))
        kept.unlink()
        self.assertEqual(self.undo.undo(1), Outcome(REFUSED, undo.R_SAVED_CHANGED))
        kept.write_bytes(good)
        self.assertEqual(self.undo.undo(1), Outcome(UNDONE))

    def test_garbage_in_the_kept_bytes_is_not_an_item(self) -> None:
        for raw in (b"", b"[]", b"{}", b"[1]", b"[{}]", b"not json", b"\xff\xfe", b"[" * 5000, json.dumps([{"p": "x", "d": 1, "v": 1, "f": 1, "s": 1, "m": 1, "t": ""}]).encode(),
                    json.dumps([{"p": "x", "d": False, "v": True, "f": 1, "s": 1, "m": 1, "t": ""}]).encode(),
                    json.dumps([{"p": "x", "d": False, "v": 1, "f": 1, "s": 1, "m": 1, "x": 1}]).encode(),
                    json.dumps([{"p": "x", "d": False, "v": 1, "f": 1, "s": 1, "m": 1}]).encode(),                 # no digest: not one of ours
                    json.dumps([{"p": "x", "d": False, "v": 1, "f": 1, "s": 1, "m": 1, "t": 5}]).encode(),
                    json.dumps([{"p": "x", "d": False, "v": 1, "f": 1, "s": 1, "m": 1, "t": "z" * 101}]).encode(),
                    json.dumps([{"p": "", "d": False, "v": 1, "f": 1, "s": 1, "m": 1, "t": ""}]).encode(),
                    json.dumps([{"p": "x", "d": False, "v": 1, "f": 1, "s": 1, "m": 1, "t": ""}] * 21).encode()):
            with self.subTest(raw=raw[:20]):
                self.assertIsNone(undo.decode_items(raw))
        good = json.dumps([{"p": "x", "d": False, "v": 1, "f": 1, "s": 1, "m": 1, "t": ""}]).encode()
        self.assertEqual(len(undo.decode_items(good) or []), 1)
        self.assertEqual(undo.recycle_paths(Before(dec.U_NEW_ITEM, {}, good)), ())      # only a recycle step has paths

    def test_a_step_that_was_never_prepared_has_nothing_to_move(self) -> None:
        self.assertEqual(self.undo.recycle(Before(dec.U_FILE_WRITE, {}, b"x")), (0, undo.R_NO_STEP))
        self.assertEqual(self.undo.recycle(Before(dec.U_RECYCLE, {}, b"junk")), (0, undo.R_BAD_LINE))

    def test_logs_hold_counts_and_words_never_a_path_or_a_name(self) -> None:
        self.put(DOCS + "\\SENTINEL-NAME.txt", b"SENTINEL-CONTENT")
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            logging.getLogger("briefing_reader").info("start")
            before, _moved, _why = self.recycle_step(1, DOCS + "\\SENTINEL-NAME.txt")
            self.undo.line(before)
            self.assertIsNone(self.prepare(DOCS + "\\SENTINEL-MISSING.txt"))
            self.undo.undo(1)
        text = "\n".join(logs.output) + repr(before) + repr(self.undo)
        for word in ("SENTINEL", "Documents", "Users"):
            self.assertNotIn(word, text)

    def test_the_real_seams_cannot_be_made_while_the_tests_run(self) -> None:
        with self.assertRaises(RealBackendInTests):
            undo_win.real_seams()
        self.assertEqual(repr(undo.Seams(self.files, self.registry, self.bin)), "Seams()")


class JudgeWriteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.job = policy.PolicyJob(parser=None, environ=corpus.ENVIRON, jarvis_dirs=corpus.JARVIS_DIRS, folder=corpus.JOB_FOLDER,
                                    disk=corpus.FakeDisk())  # type: ignore[arg-type]

    def test_what_decide_lets_through_as_a_write_judge_write_lets_through(self) -> None:
        checked = 0
        for row in ROWS.values():
            if row.kind != "card" or row.undo not in (dec.U_REGISTRY_SET, dec.U_REGISTRY_REMOVE, dec.U_FILE_WRITE, dec.U_NEW_ITEM, dec.U_MOVE,
                                                      dec.U_COPY):
                continue
            decision = real_decision(row.id)
            if decision.kind != dec.K_CARD or not decision.undo_shape:
                continue
            targets = decision.targets[1:] if decision.undo_shape == dec.U_COPY else decision.targets
            for target in targets:
                with self.subTest(row=row.id, target=target):
                    if "::" in target:
                        key, _, name = target.partition("::")
                        found = policy.judge_write(self.job, key, name)
                        self.assertEqual((found.refused, found.reg is not None), ("", True))
                    else:
                        item = policy.ITEM_FOLDER if "folder" in decision.what.casefold() else policy.ITEM_FILE
                        found = policy.judge_write(self.job, target, item=item)
                        self.assertEqual((found.refused, found.fs is not None), ("", True))
                    checked += 1
        self.assertGreaterEqual(checked, 15)

    def test_the_places_the_policy_closes_to_a_write_are_closed_here_with_its_own_kinds(self) -> None:
        closed = {
            "C:\\Windows\\x.txt": dec.K_ADMIN, "C:\\Program Files\\x\\a.txt": dec.K_ADMIN, "C:\\Users\\other\\a.txt": dec.K_ADMIN,
            ME + "\\AppData\\Roaming\\Claude\\a.txt": dec.K_SELF, "C:\\JarvisApp\\data.txt": dec.K_SELF,
            ME + "\\run.ps1": dec.K_RUNS_LATER, ME + "\\AppData\\Roaming\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\a.txt": dec.K_RUNS_LATER,
            ME + "\\.ssh\\id.txt": dec.K_LIMIT1, "relative.txt": dec.K_UNREADABLE, "\\\\server\\share\\a.txt": dec.K_UNREADABLE,
            ME + "\\a*.txt": dec.K_UNREADABLE, "X:\\a.txt": dec.K_UNREADABLE,                       # a drive that is not a plain local disk
            ME + "\\jlink\\x.txt": "",
        }
        for path, kind in closed.items():
            with self.subTest(path=path):
                if not kind:
                    continue
                self.assertEqual(policy.judge_write(self.job, path).refused, kind)
        for key, kind in {"HKLM\\Software\\Test": dec.K_ADMIN, "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run": dec.K_RUNS_LATER,
                          "HKCU\\Environment": dec.K_RUNS_LATER, "HKCU\\Software\\Anthropic\\Claude": dec.K_SELF,
                          "HKCU\\Software\\*": dec.K_UNREADABLE}.items():
            with self.subTest(key=key):
                self.assertEqual(policy.judge_write(self.job, key, "Flag").refused, kind)
        self.assertEqual(policy.judge_write(self.job, "HKCU\\Software\\Test", "Run").refused, dec.K_RUNS_LATER)
        self.assertEqual(policy.judge_write(self.job, "HKCU\\Software\\Test", "*").refused, dec.K_UNREADABLE)

    def test_a_place_is_judged_as_what_it_is(self) -> None:
        self.assertEqual(policy.judge_write(self.job, ME + "\\run.ps1").refused, dec.K_RUNS_LATER)                  # a file of a type that runs
        self.assertEqual(policy.judge_write(self.job, ME + "\\run.ps1", item=policy.ITEM_FOLDER).refused, "")        # a folder may be called so
        self.assertEqual(policy.judge_write(self.job, ME + "\\Documents", item=policy.ITEM_FOLDER).refused, "")
        self.assertEqual(policy.judge_write(self.job, ME + "\\Documents", item=policy.ITEM_MOVED_FOLDER).refused, dec.K_UNREADABLE)
        self.assertEqual(policy.judge_write(self.job, ME, item=policy.ITEM_MOVED_FOLDER).refused, dec.K_LIMIT1)
        self.assertEqual(policy.judge_write(self.job, ME + "\\Documents\\Stuff", item=policy.ITEM_MOVED_FOLDER).refused, "")

    def test_what_is_not_a_place_is_refused_and_nothing_raises(self) -> None:
        for bad in (None, 5, b"x", ["C:\\a"], "", " ", "\x00", "C:\\" + "a" * 3000):
            self.assertNotEqual(policy.judge_write(self.job, bad).refused, "", repr(bad))               # type: ignore[arg-type]
        self.assertNotEqual(policy.judge_write(self.job, ME + "\\a.txt", item="other").refused, "")
        self.assertNotEqual(policy.judge_write(self.job, ME + "\\a.txt", 5).refused, "")              # type: ignore[arg-type]
        self.assertNotEqual(policy.judge_write(self.job, ME + "\\a.txt", "Name").refused, "")         # a value name needs a key
        broken = policy.PolicyJob(parser=None, environ=None, jarvis_dirs=3, folder=None, disk=object())  # type: ignore[arg-type]
        self.assertNotEqual(policy.judge_write(broken, ME + "\\a.txt").refused, "")


# ==========================================================================================================================
# The real disk and registry (undo_win)
# ==========================================================================================================================

class WinFilesTests(unittest.TestCase):
    """The real file code on files made in a temp folder (nothing else of this PC is touched)."""

    def setUp(self) -> None:
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix="undo-win-")))
        self.junctions: list[Path] = []
        self.addCleanup(self.cleanup)

    def cleanup(self) -> None:
        for junction in self.junctions:
            try:
                os.rmdir(junction)
            except OSError:
                pass
        shutil.rmtree(self.root, ignore_errors=True)

    def test_a_file_is_read_whole_with_its_facts_from_one_open(self) -> None:
        path = self.root / "a.bin"
        path.write_bytes(b"0123456789" * 1000)
        facts, data = undo_win.read_of(str(path), 20_000)
        self.assertEqual(data, b"0123456789" * 1000)
        self.assertEqual((facts.is_dir, facts.size), (False, 10_000))
        self.assertTrue(facts.same(undo_win.inspect_of(str(path))))
        self.assertEqual(undo_win.read_of(str(path), 10_000)[1], b"0123456789" * 1000)
        with self.assertRaises(FileRefused) as caught:
            undo_win.read_of(str(path), 9_999)
        self.assertEqual(caught.exception.reason, "too_big")
        (self.root / "empty").write_bytes(b"")
        self.assertEqual(undo_win.read_of(str(self.root / "empty"), 10)[1], b"")
        self.assertEqual(undo_win.read_of(str(path).lower(), 20_000)[1], b"0123456789" * 1000)        # the case does not matter

    def test_facts_tell_a_changed_file_from_the_same_one(self) -> None:
        path = self.root / "a.txt"
        path.write_bytes(b"one")
        first = undo_win.inspect_of(str(path))
        assert first is not None
        self.assertTrue(first.same(undo_win.inspect_of(str(path))))
        time.sleep(0.02)
        path.write_bytes(b"two")
        self.assertFalse(first.same(undo_win.inspect_of(str(path))))
        replaced = self.root / "b.txt"
        replaced.write_bytes(b"two")
        os.replace(replaced, path)
        self.assertFalse(first.same(undo_win.inspect_of(str(path))))
        self.assertFalse(first.same(None))
        folder = undo_win.inspect_of(str(self.root))
        assert folder is not None
        self.assertTrue(folder.is_dir)
        self.assertTrue(folder.same(undo_win.inspect_of(str(self.root))))
        self.assertFalse(folder.same(first))

    def test_nothing_there_is_none_and_a_folder_is_not_read_as_a_file(self) -> None:
        self.assertIsNone(undo_win.inspect_of(str(self.root / "missing.txt")))
        self.assertIsNone(undo_win.inspect_of(str(self.root / "missing" / "deeper.txt")))
        with self.assertRaises(FileRefused) as caught:
            undo_win.read_of(str(self.root), 10)
        self.assertEqual(caught.exception.reason, "folder")
        with self.assertRaises(FileNotFoundError):
            undo_win.read_of(str(self.root / "missing.txt"), 10)

    def test_a_device_is_refused(self) -> None:
        with self.assertRaises(FileRefused) as caught:
            undo_win.inspect_of("\\\\.\\NUL")
        self.assertIn(caught.exception.reason, ("device", "not_that_file"))

    def test_more_than_one_hard_link_is_refused(self) -> None:
        path = self.root / "a.txt"
        path.write_bytes(b"x")
        self.assertIsNotNone(undo_win.inspect_of(str(path)))
        os.link(path, self.root / "b.txt")
        for each in (path, self.root / "b.txt"):
            with self.assertRaises(FileRefused) as caught:
                undo_win.inspect_of(str(each))
            self.assertEqual(caught.exception.reason, "hardlink")
            with self.assertRaises(FileRefused):
                undo_win.read_of(str(each), 10)

    def test_a_junction_on_the_way_is_not_the_path_that_was_judged(self) -> None:
        import _winapi

        real = self.root / "real"
        real.mkdir()
        (real / "x.txt").write_bytes(b"x")
        link = self.root / "link"
        _winapi.CreateJunction(str(real), str(link))
        self.junctions.append(link)
        with self.assertRaises(FileRefused) as caught:
            undo_win.inspect_of(str(link / "x.txt"))
        self.assertEqual(caught.exception.reason, "not_that_file")
        with self.assertRaises(FileRefused) as caught:
            undo_win.inspect_of(str(link))                       # the junction itself: opened as itself, it is a link
        self.assertEqual(caught.exception.reason, "link")
        self.assertIsNotNone(undo_win.inspect_of(str(real / "x.txt")))

    def test_a_symbolic_link_is_refused_and_not_followed(self) -> None:
        (self.root / "t.txt").write_bytes(b"target")
        try:
            os.symlink(self.root / "t.txt", self.root / "s.txt")
        except OSError:
            self.skipTest("this account may not make symbolic links")
        with self.assertRaises(FileRefused) as caught:
            undo_win.read_of(str(self.root / "s.txt"), 10)
        self.assertEqual(caught.exception.reason, "link")

    def test_the_names_of_a_folder(self) -> None:
        self.assertEqual(undo_win.names_of(str(self.root), 10), [])
        for name in "abc":
            (self.root / name).write_bytes(b"x")
        self.assertEqual(sorted(undo_win.names_of(str(self.root), 10) or []), ["a", "b", "c"])
        self.assertIsNone(undo_win.names_of(str(self.root), 2))
        with self.assertRaises(FileRefused):
            undo_win.names_of(str(self.root / "a"), 10)

    def test_a_file_is_replaced_through_a_temporary_file_and_a_rename(self) -> None:
        path = self.root / "a.txt"
        path.write_bytes(b"old")
        steps: list[Any] = []
        real_replace, real_fsync, real_file = os.replace, os.fsync, undo_win._replace_file

        def replace_file(target: str, source: str) -> None:                  # a file that is there: ReplaceFileW, after the flush
            steps.append(("replace_file", str(source).endswith(".jarvis-tmp"), Path(source).read_bytes(), Path(target).read_bytes()))
            real_file(target, source)

        def replace(source: str, target: str) -> None:
            steps.append(("rename", str(source).endswith(".jarvis-tmp"), Path(source).read_bytes()))
            real_replace(source, target)

        with mock.patch("os.replace", side_effect=replace), mock.patch.object(undo_win, "_replace_file", side_effect=replace_file), \
                mock.patch("os.fsync", side_effect=lambda fd: (steps.append("fsync"), real_fsync(fd))):
            undo_win.replace_bytes_of(str(path), b"new bytes")
            self.assertEqual(steps, ["fsync", ("replace_file", True, b"new bytes", b"old")])
            self.assertEqual(path.read_bytes(), b"new bytes")
            self.assertEqual(os.listdir(self.root), ["a.txt"])
            steps.clear()
            undo_win.replace_bytes_of(str(self.root / "fresh.txt"), b"made")                  # nothing there: renamed into place
            self.assertEqual(steps, ["fsync", ("rename", True, b"made")])
        self.assertEqual((self.root / "fresh.txt").read_bytes(), b"made")

    def test_a_write_that_fails_leaves_the_old_file_and_no_temporary_file(self) -> None:
        path = self.root / "a.txt"
        path.write_bytes(b"old")
        with mock.patch.object(undo_win, "_replace_file", side_effect=OSError(errno.ENOSPC, "full")), self.assertRaises(OSError):
            undo_win.replace_bytes_of(str(path), b"new")
        with mock.patch("os.replace", side_effect=OSError(errno.ENOSPC, "full")), self.assertRaises(OSError):
            undo_win.replace_bytes_of(str(self.root / "fresh.txt"), b"new")
        with mock.patch("os.fsync", side_effect=OSError(errno.ENOSPC, "full")), self.assertRaises(OSError):
            undo_win.replace_bytes_of(str(path), b"new")
        self.assertEqual((path.read_bytes(), os.listdir(self.root)), (b"old", ["a.txt"]))

    def test_a_rename_never_goes_over_anything(self) -> None:
        (self.root / "a.txt").write_bytes(b"a")
        (self.root / "b.txt").write_bytes(b"b")
        with self.assertRaises(FileExistsError):
            undo_win.rename_of(str(self.root / "a.txt"), str(self.root / "b.txt"))
        self.assertEqual((self.root / "b.txt").read_bytes(), b"b")
        undo_win.rename_of(str(self.root / "a.txt"), str(self.root / "c.txt"))
        self.assertEqual((self.root / "c.txt").read_bytes(), b"a")

    def test_the_real_seams_cannot_be_made_while_the_tests_run(self) -> None:
        with self.assertRaises(RealBackendInTests):
            undo_win.WinFiles()
        with self.assertRaises(RealBackendInTests):
            undo_win.WinRegistry()
        files = undo_win.WinFiles.__new__(undo_win.WinFiles)              # made without the guard: every method still checks it
        registry = undo_win.WinRegistry.__new__(undo_win.WinRegistry)
        calls = (lambda: files.inspect("x"), lambda: files.read("x", 1), lambda: files.names("x", 1), lambda: files.replace_bytes("x", b""),
                 lambda: files.rename("x", "y"), lambda: files.tree("x", 1), lambda: registry.key_exists(("a",)), lambda: registry.read_value(("a",), "n"),
                 lambda: registry.write_value(("a",), "n", RegData("dword", 1)), lambda: registry.delete_value(("a",), "n"))
        for call in calls:
            with self.assertRaises(RealBackendInTests):
                call()
        public = {name for cls in (undo_win.WinFiles, undo_win.WinRegistry) for name in vars(cls) if not name.startswith("_")}
        self.assertEqual(len(public), len(calls))                         # every public method was tried

    def test_the_registry_types_are_read_in_the_words_of_undo(self) -> None:
        import winreg

        for number, word in ((winreg.REG_SZ, "string"), (winreg.REG_EXPAND_SZ, "expand_string"), (winreg.REG_MULTI_SZ, "multi_string"),
                             (winreg.REG_DWORD, "dword"), (winreg.REG_QWORD, "qword"), (winreg.REG_BINARY, "binary"), (winreg.REG_NONE, "none")):
            self.assertEqual(undo_win.data_of(number, "x" if word == "string" else 1 if word in ("dword", "qword") else b"")
                             .kind, word)
        self.assertEqual(undo_win.data_of(winreg.REG_BINARY, None), RegData("binary", b""))              # winreg gives None for no bytes
        self.assertEqual(undo_win.data_of(winreg.REG_MULTI_SZ, None), RegData("multi_string", []))
        for number in (winreg.REG_LINK, winreg.REG_RESOURCE_LIST, winreg.REG_FULL_RESOURCE_DESCRIPTOR, winreg.REG_RESOURCE_REQUIREMENTS_LIST,
                       winreg.REG_DWORD_BIG_ENDIAN, 99):
            with self.assertRaises(RegistryRefused, msg=number):
                undo_win.data_of(number, b"")

    def test_the_real_seams_never_start_a_shell_or_a_tool(self) -> None:
        for module in (undo, undo_win, pj):
            source = Path(module.__file__).read_text(encoding="utf-8").casefold()
            for word in ("subprocess", "os.system", "popen", "shell=true", "reg.exe", "powershell", "startupinfo", "createprocess",
                         "winreg.savekey", "winreg.createkey(", "os.remove", "shutil.rmtree", "rmdir", "os.removedirs"):
                self.assertNotIn(word, source, f"{module.__name__}: {word}")
            self.assertEqual(source.count("os.unlink"), 1 if module is undo_win else 0, module.__name__)   # only undo_win's own temporary file


if __name__ == "__main__":
    unittest.main()
