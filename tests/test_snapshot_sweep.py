"""Empty jarvis-snapshots-* folders an earlier Jarvis left in %TEMP% are removed (bug hunt E-B10); nothing else is."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from briefing_reader import snapshot_engine


class SweepTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        patcher = mock.patch.object(tempfile, "tempdir", str(self.base))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.now = time.time()

    def folder(self, name: str, *, age_s: float, file: bool = False) -> Path:
        path = self.base / name
        path.mkdir()
        if file:
            (path / "kept.txt").write_text("the owner's", encoding="utf-8")
        os.utime(path, (self.now - age_s, self.now - age_s))
        return path

    def test_only_old_empty_snapshot_folders_go(self) -> None:
        day = snapshot_engine.SWEEP_AFTER_S
        old = [self.folder(f"jarvis-snapshots-old{n}", age_s=day * 3) for n in range(3)]
        with_file = self.folder("jarvis-snapshots-full", age_s=day * 3, file=True)
        young = self.folder("jarvis-snapshots-young", age_s=60)
        mine = self.folder("jarvis-snapshots-mine", age_s=day * 3)
        other = self.folder("someone-elses-folder", age_s=day * 3)
        (self.base / "jarvis-snapshots-a-file").write_text("x", encoding="utf-8")
        self.assertEqual(snapshot_engine.sweep_old_folders(keep=str(mine), now=self.now), 3)
        self.assertFalse(any(path.exists() for path in old))
        for path in (with_file, young, mine, other, self.base / "jarvis-snapshots-a-file"):
            self.assertTrue(path.exists(), path.name)
        self.assertTrue((with_file / "kept.txt").exists())

    def test_the_first_download_folder_sweeps_once(self) -> None:
        self.folder("jarvis-snapshots-left", age_s=snapshot_engine.SWEEP_AFTER_S * 2)
        with mock.patch.object(snapshot_engine, "_DOWNLOAD_FOLDER", []), mock.patch.object(snapshot_engine.atexit,
                                                                                         "register"):
            made = snapshot_engine.download_folder()
            self.assertEqual(snapshot_engine.download_folder(), made)
        self.assertFalse((self.base / "jarvis-snapshots-left").exists())
        self.assertTrue(Path(made).is_dir() and Path(made).parent == self.base)


if __name__ == "__main__":
    unittest.main()
