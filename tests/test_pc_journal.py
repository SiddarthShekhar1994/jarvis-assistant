"""briefing_reader.pcjob.journal (PLAN-full-access section 5, BRIEF pc-6): the PC job's undo journal. One JSON Lines file a job in a ``pc``
folder beside ``settings``; a line is written, flushed and fsync'd before it returns (the write-ahead rule); kept bytes are written to
a temporary name and renamed; jobs older than 30 days are purged with their kept bytes. Only temporary folders are used."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from briefing_reader.desktop import journal as dj
from briefing_reader.desktop import settings_journal as sj
from briefing_reader.desktop.backend import RealBackendInTests
from briefing_reader.pcjob import decision as dec
from briefing_reader.pcjob import journal as pj

DAY = 86_400.0
NOW = 1_800_000_000.0
SECRET_PATH = "C:\\Users\\sentinel-owner\\Documents\\sentinel-file.txt"


def record(seq: int = 1, state: str = pj.DOING, shape: str = dec.U_FILE_WRITE, **fields) -> pj.PcRecord:
    return pj.PcRecord(seq, shape, state, **fields)


class JournalCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix="pc-journal-")))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.journal = pj.PcJournal(self.root, "job1", clock=lambda: NOW)


class RecordTests(JournalCase):
    def test_a_record_goes_to_disk_and_comes_back_as_it_was(self) -> None:
        data = {"path": SECRET_PATH, "size": 12, "there": True, "big": (1 << 100) + 7}
        saved = self.journal.append(record(3, pj.DOING, dec.U_REGISTRY_SET, data=data))
        self.assertEqual(saved.at, NOW)
        records, bad = self.journal.read()
        self.assertEqual((len(records), bad), (1, 0))
        self.assertEqual(records[0], saved)
        self.assertEqual(records[0].data, data)
        self.assertEqual((records[0].seq, records[0].shape, records[0].state, records[0].undo), (3, dec.U_REGISTRY_SET, "doing", False))

    def test_the_file_is_plain_ascii_json_lines_in_the_pc_folder_beside_settings(self) -> None:
        self.journal.append(record(data={"path": "C:\\caf\u00e9\\\u4e2d.txt"}))
        self.assertEqual(self.journal.path, self.root / "pc" / "job1.jsonl")
        raw = self.journal.path.read_bytes()
        raw.decode("ascii")
        self.assertEqual(len(raw.split(b"\n")), 2)
        self.assertEqual(self.journal.records()[0].data["path"], "C:\\caf\u00e9\\\u4e2d.txt")
        self.assertEqual(pj.pc_folder(self.root).parent, sj.settings_folder(self.root).parent)
        self.assertNotEqual(pj.pc_folder(self.root), sj.settings_folder(self.root))

    def test_the_recycle_tools_step_is_a_shape_of_its_own(self) -> None:
        self.assertIn(dec.U_RECYCLE, pj.SHAPES)
        self.journal.append(record(1, pj.DOING, dec.U_RECYCLE, data={"n": 20, "size": 5}))
        self.assertEqual(self.journal.records()[0].shape, dec.U_RECYCLE)

    def test_a_line_that_is_not_a_record_is_counted_and_left_out(self) -> None:
        self.journal.append(record(1))
        good = self.journal.path.read_bytes()
        bad_lines = [
            {"seq": 0, "shape": dec.U_FILE_WRITE, "state": "doing"},                       # step numbers start at 1
            {"seq": True, "shape": dec.U_FILE_WRITE, "state": "doing"},
            {"seq": 10_000, "shape": dec.U_FILE_WRITE, "state": "doing"},
            {"seq": 1, "shape": "service", "state": "doing"},                              # no undo shape of that name
            {"seq": 1, "shape": dec.U_FILE_WRITE, "state": "exploded"},
            {"seq": 1, "shape": dec.U_FILE_WRITE, "state": "doing", "undo": "yes"},
            {"seq": 1, "shape": dec.U_FILE_WRITE, "state": "doing", "reason": "x" * 61},
            {"seq": 1, "shape": dec.U_FILE_WRITE, "state": "doing", "data": {"Bad Name": 1}},
            {"seq": 1, "shape": dec.U_FILE_WRITE, "state": "doing", "data": {"a": 1.5}},
            {"seq": 1, "shape": dec.U_FILE_WRITE, "state": "doing", "data": {"a": ["x"]}},
            {"seq": 1, "shape": dec.U_FILE_WRITE, "state": "doing", "data": {"a": "x" * 1101}},
            {"seq": 1, "shape": dec.U_FILE_WRITE, "state": "doing", "data": {f"a{n}": n for n in range(17)}},
            {"seq": 1, "shape": dec.U_FILE_WRITE, "state": "doing", "data": [1]},
            [1, 2], "text", 5, None,
        ]
        junk = b"".join(json.dumps(each).encode("ascii") + b"\n" for each in bad_lines) + b"not json\n\xff\xfe\n" + b"{" * 100 + b"\n"
        self.journal.path.write_bytes(good + junk)
        records, bad = self.journal.read()
        self.assertEqual(len(records), 1)
        self.assertEqual(bad, len(bad_lines) + 3)

    def test_too_many_or_too_long_fields_are_never_written(self) -> None:
        with self.assertRaises(dj.JournalError):
            self.journal.append(record(data={"a": "x" * 70_000}))
        self.assertFalse(self.journal.path.exists())

    def test_the_repr_shows_no_contents(self) -> None:
        item = record(2, pj.DONE, data={"path": SECRET_PATH})
        self.assertNotIn("sentinel", repr(item))
        self.assertNotIn("sentinel", repr(self.journal) + repr(self.root.name + "x"))
        self.assertEqual(repr(item), "PcRecord(2, write_file, done)")

    def test_a_job_id_is_a_name_never_a_path(self) -> None:
        for bad in ("", "..", "a/b", "a\\b", "a.b", "a b", "x" * 100):
            with self.assertRaises(ValueError, msg=bad):
                pj.PcJournal(self.root, bad)
        pj.PcJournal(self.root, "job_1-2")


class WriteAheadTests(JournalCase):
    def test_a_line_is_fsynced_before_append_returns(self) -> None:
        order: list[str] = []
        real_fsync = os.fsync

        def fsync(descriptor: int) -> None:
            order.append(("fsync", self.journal.path.read_bytes().count(b"\n")))
            real_fsync(descriptor)

        with mock.patch("os.fsync", side_effect=fsync):
            self.journal.append(record(1))
        self.assertEqual(order, [("fsync", 1)])                      # the line was already in the file when it was synced

    def test_when_it_cannot_be_saved_nothing_may_run(self) -> None:
        (self.root / "pc").write_bytes(b"a file where the folder should be")
        with self.assertRaises(dj.JournalError):
            self.journal.append(record(1))
        with mock.patch("os.fsync", side_effect=OSError(28, "disk full")):
            fine = pj.PcJournal(self.root / "other", "job1")
            with self.assertRaises(dj.JournalError):
                fine.append(record(1))

    def test_a_torn_last_line_does_not_swallow_the_next_record(self) -> None:
        self.journal.append(record(1))
        with open(self.journal.path, "ab") as handle:
            handle.write(b'{"seq":2,"shape":"write_file","sta')               # a crash in the middle of a line
        self.journal.append(record(2, pj.DONE))
        records, bad = self.journal.read()
        self.assertEqual([each.seq for each in records], [1, 2])
        self.assertEqual(bad, 1)

    def test_a_line_is_appended_never_rewritten(self) -> None:
        self.journal.append(record(1, pj.DOING))
        first = self.journal.path.read_bytes()
        self.journal.append(record(1, pj.DONE))
        self.assertTrue(self.journal.path.read_bytes().startswith(first))

    def test_the_log_holds_ids_and_error_types_only(self) -> None:
        with self.assertLogs(level="DEBUG") as logs, mock.patch("os.fsync", side_effect=OSError(28, SECRET_PATH)):
            logging.getLogger("x").info("start")
            with self.assertRaises(dj.JournalError):
                self.journal.append(record(1, data={"path": SECRET_PATH}))
        text = "\n".join(each.getMessage() for each in logs.records)
        self.assertIn("job1", text)
        self.assertNotIn("sentinel", text)


class ItemTests(JournalCase):
    def test_a_steps_state_is_its_latest_line(self) -> None:
        self.journal.append(record(1, pj.DOING, data={"a": 1}))
        self.assertEqual(self.journal.items()[1].state, "doing")
        self.journal.append(record(1, pj.DONE, data={"b": 2}))
        self.journal.append(record(2, pj.DOING, shape=dec.U_NEW_ITEM))
        items = self.journal.items()
        self.assertEqual({seq: each.state for seq, each in items.items()}, {1: "done", 2: "doing"})
        self.assertEqual(items[1].doing.data, {"a": 1})
        self.assertEqual(items[1].done.data, {"b": 2})
        self.assertEqual(items[1].key, dec.U_FILE_WRITE)

    def test_an_undo_in_flight_and_an_undo_that_finished(self) -> None:
        self.journal.append(record(1, pj.DOING))
        self.journal.append(record(1, pj.DONE))
        self.journal.append(record(1, pj.DOING, undo=True))
        item = self.journal.items()[1]
        self.assertTrue(item.undoing)
        self.assertEqual(item.done.state, "done")                    # the change's own line, not the Undo's
        self.journal.append(record(1, pj.UNDONE, undo=True))
        self.assertEqual(self.journal.items()[1].state, "undone")

    def test_a_line_of_another_shape_for_the_same_step_is_ignored(self) -> None:
        self.journal.append(record(1, pj.DOING, shape=dec.U_FILE_WRITE))
        self.journal.append(record(1, pj.DONE, shape=dec.U_NEW_ITEM))
        self.assertEqual(self.journal.items()[1].state, "doing")


class KeptBytesTests(JournalCase):
    def test_bytes_are_kept_beside_the_journal_and_read_back_exactly(self) -> None:
        data = bytes(range(256)) * 40
        name = self.journal.keep_bytes(2, data)
        self.assertEqual(name, "job1-2.keep")
        self.assertEqual((self.root / "pc" / name).read_bytes(), data)
        self.assertEqual(self.journal.read_kept(2), data)
        self.assertIsNone(self.journal.read_kept(3))
        self.assertIsNone(self.journal.read_kept(2, now=True))
        self.assertEqual(self.journal.keep_bytes(2, b"then", now=True), "job1-2-now-1.keep")
        self.assertEqual(self.journal.read_kept(2, now=True), b"then")
        self.assertEqual(self.journal.read_kept(2), data)
        self.assertEqual(self.journal.keep_bytes(2, b"", now=False), "job1-2.keep")
        self.assertEqual(self.journal.read_kept(2), b"")

    def test_they_are_written_to_a_temporary_name_flushed_and_renamed(self) -> None:
        steps: list[str] = []
        real_replace, real_fsync = os.replace, os.fsync

        def replace(source: str, target: str) -> None:
            steps.append(("replace", Path(source).name.endswith(".tmp"), Path(target).name, Path(source).read_bytes()))
            real_replace(source, target)

        def fsync(descriptor: int) -> None:
            steps.append(("fsync",))
            real_fsync(descriptor)

        with mock.patch("os.replace", side_effect=replace), mock.patch("os.fsync", side_effect=fsync):
            self.journal.keep_bytes(1, b"old bytes")
        self.assertEqual(steps, [("fsync",), ("replace", True, "job1-1.keep", b"old bytes")])
        self.assertEqual([each.name for each in (self.root / "pc").iterdir()], ["job1-1.keep"])

    def test_a_failed_keep_leaves_nothing_half_written_and_the_old_bytes_alone(self) -> None:
        self.journal.keep_bytes(1, b"first")
        with mock.patch("os.replace", side_effect=OSError(28, "disk full")), self.assertRaises(dj.JournalError):
            self.journal.keep_bytes(1, b"second")
        self.assertEqual(self.journal.read_kept(1), b"first")
        self.assertEqual([each.name for each in (self.root / "pc").iterdir()], ["job1-1.keep"])

    def test_more_than_the_cap_is_not_kept(self) -> None:
        with mock.patch.object(pj, "MAX_KEPT", 10):
            self.journal.keep_bytes(1, b"x" * 10)
            with self.assertRaises(dj.JournalError):
                self.journal.keep_bytes(2, b"x" * 11)
        self.assertIsNone(self.journal.read_kept(2))
        with self.assertRaises(dj.JournalError):
            self.journal.keep_bytes(3, "not bytes")                                 # type: ignore[arg-type]
        self.assertEqual(pj.MAX_KEPT, 50 * 1024 * 1024)

    def test_a_step_number_is_a_small_number(self) -> None:
        for bad in (0, 10_000, -1, True, "1", None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.journal.kept_name(bad)                                          # type: ignore[arg-type]


class PurgeTests(JournalCase):
    def make(self, job_id: str, age_days: float, *, kept: tuple[str, ...] = ()) -> pj.PcJournal:
        made = pj.PcJournal(self.root, job_id, clock=lambda: NOW - age_days * DAY)
        made.append(record(1))
        for name in kept:
            (self.root / "pc" / name).write_bytes(b"k")
        return made

    def test_jobs_older_than_30_days_go_with_their_kept_bytes_only(self) -> None:
        self.make("old", 31, kept=("old-1.keep", "old-2-now-1.keep"))
        self.make("old-1", 1, kept=("old-1-3.keep",))                   # another job whose id starts the way "old" does
        self.make("new", 29, kept=("new-1.keep",))
        (self.root / "pc" / "readme.txt").write_text("not ours")
        self.assertEqual(pj.purge(self.root, now=NOW), 1)
        names = sorted(each.name for each in (self.root / "pc").iterdir())
        self.assertEqual(names, ["new-1.keep", "new.jsonl", "old-1-3.keep", "old-1.jsonl", "readme.txt"])

    def test_the_age_is_its_newest_record_not_the_file_time(self) -> None:
        job = self.make("a", 40)
        os.utime(job.path, (NOW, NOW))                                   # touched today, but its last line is old
        self.assertEqual(pj.purge(self.root, now=NOW), 1)
        job = self.make("b", 40)
        pj.PcJournal(self.root, "b", clock=lambda: NOW - DAY).append(record(2))
        self.assertEqual(pj.purge(self.root, now=NOW), 0)
        self.assertTrue(job.path.exists())

    def test_the_days_can_be_set_and_nothing_else_in_the_folder_is_touched(self) -> None:
        self.make("a", 5)
        self.assertEqual(pj.purge(self.root, now=NOW, days=3), 1)
        self.assertEqual(pj.purge(self.root / "missing", now=NOW), 0)
        self.assertEqual(pj.job_files(self.root), [])

    def test_a_folder_named_like_a_job_is_not_a_job(self) -> None:
        (self.root / "pc" / "fake.jsonl").mkdir(parents=True)
        self.assertEqual(pj.job_files(self.root), [])
        self.assertEqual(pj.purge(self.root, now=NOW + 100 * DAY), 0)


class UnreadableRecordTests(JournalCase):
    """A record that read() would drop is never "saved": the command it comes before does not run (B6)."""

    def test_what_cannot_be_read_back_is_not_saved(self) -> None:
        bad = [record(0), record(10_000), record(-1), record(True), record(3.0), record("7"),             # type: ignore[arg-type]
               record(1, data={"t": "x" * 1101}), record(1, data={"Bad Name": 1}), record(1, data={f"n{i}": i for i in range(17)}),
               record(1, data={"f": 1.5}), record(1, shape="other_shape"), record(1, state="somewhere"), record(1, reason="r" * 61),
               record(1, at=float("nan")), record(1, data={"b": b"bytes"})]                                      # type: ignore[dict-item]
        for each in bad:
            with self.subTest(record=repr(each)), self.assertRaises(dj.JournalError):
                self.journal.append(each)
        self.assertFalse(self.journal.path.exists())                        # nothing of it was written
        self.assertEqual(self.journal.append(record(1, data={"t": "x" * 1100})).seq, 1)       # the edge is fine

    def test_a_step_number_that_cannot_be_kept_is_a_journal_error_not_a_value_error(self) -> None:
        for bad in (0, 10_000, -1, True):
            with self.subTest(seq=bad), self.assertRaises(dj.JournalError):
                self.journal.keep_bytes(bad, b"x")                                    # type: ignore[arg-type]
        self.assertEqual(os.listdir(self.root / "pc") if (self.root / "pc").exists() else [], [])

    def test_a_time_that_is_not_a_number_is_not_a_record(self) -> None:
        self.assertIsNone(pj.PcRecord.from_json({"seq": 1, "shape": dec.U_FILE_WRITE, "state": "doing", "at": float("inf")}))
        self.assertIsNone(pj.PcRecord.from_json({"seq": 1, "shape": dec.U_FILE_WRITE, "state": "doing", "at": float("nan")}))


class ReadingTests(JournalCase):
    def test_a_line_that_breaks_the_reading_is_one_bad_line_not_a_crash(self) -> None:
        self.journal.append(record(1))
        with open(self.journal.path, "ab") as handle:
            handle.write(b'{"seq":1,"shape":"write_file","state":"doing","at":1' + b"0" * 400 + b"}\n")     # a number too big for a float
            handle.write(b"[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[\n")
        self.journal.append(record(2))
        records, bad = self.journal.read()
        self.assertEqual(([each.seq for each in records], bad), ([1, 2], 2))

    def test_a_journal_over_16_mb_is_not_read(self) -> None:
        self.journal.append(record(1))
        with open(self.journal.path, "ab") as handle:
            handle.write(b"\n" + b" " * (pj.MAX_JOURNAL + 10))
        with self.assertRaises(dj.JournalError):
            self.journal.read()
        with self.assertRaises(dj.JournalError):
            self.journal.items()
        self.assertGreater(pj.last_activity(self.journal.path), 0)                    # purge can still tell how old it is

    def test_a_journal_that_cannot_be_opened_is_a_journal_error(self) -> None:
        (self.root / "pc" / "job2.jsonl").mkdir(parents=True)                          # a folder where the file should be
        with self.assertRaises(dj.JournalError):
            pj.PcJournal(self.root, "job2").read()
        self.assertEqual(pj.PcJournal(self.root, "nothing").read(), ([], 0))             # no file is no records


class ConcurrentWriteTests(JournalCase):
    def test_threads_writing_one_journal_take_turns_and_lose_nothing(self) -> None:
        errors: list[BaseException] = []

        def work(number: int) -> None:
            try:
                for step in range(60):
                    self.journal.append(record(number * 100 + step + 1, data={"n": number}))
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=work, args=(number,)) for number in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        records, bad = self.journal.read()
        self.assertEqual((errors, bad, len(records)), ([], 0, 480))
        self.assertEqual(len({each.seq for each in records}), 480)

    def test_the_settings_journal_takes_turns_too(self) -> None:
        settings = sj.SettingsJournal(self.root, "run1")

        def work(number: int) -> None:
            for step in range(40):
                settings.append(sj.Record(number * 100 + step + 1, "recipe", "key", sj.DOING))

        threads = [threading.Thread(target=work, args=(number,)) for number in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        records, bad = settings.read()
        self.assertEqual((bad, len(records)), (0, 240))

    def test_two_names_of_one_file_share_one_lock(self) -> None:
        path = self.root / "pc" / "x.jsonl"
        (self.root / "pc").mkdir(parents=True)
        self.assertIs(sj._lock_of(path), sj._lock_of(Path(str(path).upper())))
        self.assertIs(sj._lock_of(path), sj._lock_of(self.root / "pc" / ".." / "pc" / "x.jsonl"))


class StepTests(JournalCase):
    def test_a_step_the_job_has_used_is_known(self) -> None:
        self.assertFalse(self.journal.has_step(1))
        self.journal.append(record(1))
        self.assertTrue(self.journal.has_step(1))
        self.journal.keep_bytes(2, b"kept")
        self.assertTrue(self.journal.has_step(2))                                    # kept bytes alone count
        self.assertFalse(self.journal.has_step(3))

    def test_every_attempt_of_an_undo_keeps_its_own_copy(self) -> None:
        self.assertEqual(self.journal.next_now(2), 1)
        self.journal.keep_bytes(2, b"first", now=1)
        self.assertEqual(self.journal.next_now(2), 2)
        self.journal.keep_bytes(2, b"second", now=2)
        self.assertEqual((self.journal.read_kept(2, now=1), self.journal.read_kept(2, now=2)), (b"first", b"second"))
        self.assertEqual(self.journal.kept_name(2, now=2), "job1-2-now-2.keep")
        for number in range(3, pj.MAX_NOW + 1):
            self.journal.keep_bytes(2, b"x", now=number)
        with self.assertRaises(dj.JournalError):
            self.journal.next_now(2)

    def test_kept_bytes_over_the_cap_are_not_read_back(self) -> None:
        (self.root / "pc").mkdir(parents=True)
        (self.root / "pc" / "job1-1.keep").write_bytes(b"x" * (pj.MAX_KEPT + 1))
        self.assertIsNone(self.journal.read_kept(1))


class PurgeLitterTests(JournalCase):
    def make(self, job_id: str, age_days: float) -> pj.PcJournal:
        made = pj.PcJournal(self.root, job_id, clock=lambda: NOW - age_days * DAY)
        made.append(record(1))
        return made

    def put(self, name: str, age_days: float) -> Path:
        path = self.root / "pc" / name
        path.write_bytes(b"k")
        os.utime(path, (NOW - age_days * DAY, NOW - age_days * DAY))
        return path

    def test_a_purged_job_takes_its_temporary_files_and_every_copy_with_it(self) -> None:
        self.make("old", 31)
        for name in ("old-1.keep", "old-1-now-1.keep", "old-1-now-2.keep", "old-1.keep.0a1b2c.jarvis-tmp", "old-2-now-1.keep.ffffff.jarvis-tmp"):
            self.put(name, 1)
        self.make("old-1", 1)
        self.put("old-1-3.keep", 1)
        self.assertEqual(pj.purge(self.root, now=NOW), 1)
        self.assertEqual(sorted(each.name for each in (self.root / "pc").iterdir()), ["old-1-3.keep", "old-1.jsonl"])

    def test_kept_bytes_and_temp_files_older_than_30_days_with_no_job_are_removed(self) -> None:
        self.make("live", 1)
        self.put("gone-1.keep", 40)                                  # its job file is gone: old litter
        self.put("gone-2-now-1.keep", 40)
        self.put("live-1.keep.abcdef.jarvis-tmp", 40)                # a crashed temp file, even of a live job
        self.put("gone-3.keep", 2)                                   # young: its job may be on its way
        self.put("live-1.keep", 40)                                  # a live job's kept bytes stay while the job does
        self.put("note.txt", 90)                                     # not ours
        pj.purge(self.root, now=NOW)
        self.assertEqual(sorted(each.name for each in (self.root / "pc").iterdir()),
                         ["gone-3.keep", "live-1.keep", "live.jsonl", "note.txt"])

    def test_a_kept_file_in_use_keeps_its_job_and_both_go_at_the_next_purge(self) -> None:
        job = self.make("old", 31)
        kept = self.put("old-1.keep", 1)
        real_unlink = Path.unlink

        def unlink(path: Path, missing_ok: bool = False) -> None:
            if path.name.endswith(".keep"):
                raise PermissionError(13, "in use")
            real_unlink(path, missing_ok=missing_ok)

        with mock.patch.object(Path, "unlink", unlink):
            self.assertEqual(pj.purge(self.root, now=NOW), 0)               # no crash; nothing half done
        self.assertTrue(job.path.exists() and kept.exists())
        self.assertEqual(pj.purge(self.root, now=NOW), 1)
        self.assertFalse(job.path.exists() or kept.exists())

    def test_a_job_with_a_broken_journal_file_is_still_aged_by_its_file(self) -> None:
        job = self.make("big", 40)
        with open(job.path, "ab") as handle:
            handle.write(b"\n" + b" " * (pj.MAX_JOURNAL + 10))
        os.utime(job.path, (NOW - 40 * DAY, NOW - 40 * DAY))
        self.assertEqual(pj.purge(self.root, now=NOW), 1)


class IsolationTests(JournalCase):
    def test_the_other_journals_never_see_a_pc_job_and_it_never_sees_theirs(self) -> None:
        self.journal.append(record(1))
        settings = sj.SettingsJournal(self.root, "run1")
        settings.append(sj.Record(1, "recipe", "key", sj.DOING))
        self.assertEqual(dj.journal_files(self.root), [])
        self.assertEqual(sj.run_files(self.root), [self.root / "settings" / "run1.jsonl"])
        self.assertEqual(pj.job_files(self.root), [self.root / "pc" / "job1.jsonl"])
        self.assertEqual(dj.purge(self.root, now=NOW + 99 * DAY), 0)
        self.assertEqual(sj.purge(self.root, now=NOW + 99 * DAY), 1)
        self.assertTrue(self.journal.path.exists())

    def test_the_real_folder_is_never_used_while_the_tests_run(self) -> None:
        with self.assertRaises(RealBackendInTests):
            pj.default_folder()

    def test_the_settings_journal_keeps_the_same_words_for_its_own_log(self) -> None:
        settings = sj.SettingsJournal(self.root, "run1")
        with self.assertLogs("briefing_reader.desktop.settings_journal", "WARNING") as logs, \
                mock.patch("os.fsync", side_effect=OSError(28, "full")):
            with self.assertRaises(dj.JournalError) as caught:
                settings.append(sj.Record(1, "recipe", "key", sj.DOING))
        self.assertTrue(logs.records[0].getMessage().startswith("Settings journal run1: a record was not saved"))
        self.assertIn("settings journal", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
