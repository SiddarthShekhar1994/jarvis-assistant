"""coder.git (PLAN-coder part 3): the checkpoint, the job's branch, the commit and Undo, on throwaway git repos in a
temp folder. No hook ever runs, the owner's uncommitted and staged work survives Undo, files the owner changed after the
job are left alone, and the job's work stays on its branch."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from briefing_reader.coder import git as cgit


def sh(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args], cwd=folder,
                          capture_output=True, check=True)
    return done.stdout.decode().strip()


@unittest.skipUnless(shutil.which("git"), "git not installed")
class GitJobTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="coder-git-"))
        self.repo = Path(os.path.realpath(self.root / "proj"))
        self.repo.mkdir()
        sh(self.repo, "init", "-q", "-b", "main")
        sh(self.repo, "config", "user.name", "Owner")
        sh(self.repo, "config", "user.email", "owner@example.invalid")
        (self.repo / "app.py").write_text("one\n")
        (self.repo / "keep.txt").write_text("keep\n")
        (self.repo / ".gitignore").write_text("node_modules/\n")
        sh(self.repo, "add", "-A")
        sh(self.repo, "commit", "-qm", "start")
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho ran > hook-ran.txt\nexit 1\n")
        for name in ("post-checkout", "commit-msg", "post-commit"):
            (self.repo / ".git" / "hooks" / name).write_text("#!/bin/sh\necho ran > hook-ran.txt\n")
        self.data = self.root / "job"

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def job(self) -> cgit.GitJob:
        return cgit.GitJob(self.repo, "abc123def", self.data)

    def test_probe(self) -> None:
        info = cgit.probe(self.repo)
        self.assertEqual((info.repo, info.branch, info.dirty, info.has_commits), (True, "main", 0, True))
        (self.repo / "new.txt").write_text("x")
        self.assertEqual(cgit.probe(self.repo).dirty, 1)
        sub = self.repo / "sub"
        sub.mkdir()
        self.assertEqual((cgit.probe(sub).repo, cgit.probe(sub).inside_repo), (False, True))
        plain = self.root / "plain"
        plain.mkdir()
        self.assertFalse(cgit.probe(plain).repo)
        sh(self.repo, "remote", "add", "origin", "https://github.com/someone/planner-app.git")
        self.assertEqual(cgit.probe(self.repo).remote, "someone/planner-app")

    def test_prepare_leaves_files_and_index_alone(self) -> None:
        (self.repo / "app.py").write_text("owner edit\n")
        (self.repo / "staged.txt").write_text("staged\n")
        sh(self.repo, "add", "staged.txt")
        before = sh(self.repo, "status", "--porcelain")
        branch = self.job().prepare("Dark mode!")
        self.assertEqual(branch, "jarvis/dark-mode-abc123")
        self.assertEqual(sh(self.repo, "symbolic-ref", "--short", "HEAD"), branch)
        self.assertEqual(sh(self.repo, "status", "--porcelain"), before)
        self.assertEqual((self.repo / "app.py").read_text(), "owner edit\n")
        self.assertFalse((self.repo / "hook-ran.txt").exists())
        self.assertTrue(sh(self.repo, "rev-parse", "refs/jarvis/checkpoints/abc123def"))

    def test_commit_then_undo_puts_everything_back(self) -> None:
        (self.repo / "app.py").write_text("owner edit\n")             # the owner's own uncommitted change
        (self.repo / "staged.txt").write_text("staged\n")
        sh(self.repo, "add", "staged.txt")
        (self.repo / "untracked.txt").write_text("mine\n")
        status_before = sh(self.repo, "status", "--porcelain")
        job = self.job()
        job.prepare("Dark mode")
        # The job: edits app.py, adds a file in a new folder, deletes keep.txt; npm drops ignored files.
        (self.repo / "app.py").write_text("owner edit\njob line\n")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "theme.css").write_text("dark\n")
        (self.repo / "keep.txt").unlink()
        (self.repo / "node_modules").mkdir()
        (self.repo / "node_modules" / "pkg.js").write_text("x")
        changed = dict((path, status) for status, path in job.changed())
        self.assertEqual(changed, {"app.py": "M", "src/theme.css": "A", "keep.txt": "D"})
        self.assertEqual(job.counts("app.py"), (1, 0))   # against the checkpoint, which has the owner's edit
        commit = job.commit("Jarvis: Dark mode")
        self.assertTrue(commit)
        self.assertFalse((self.repo / "hook-ran.txt").exists())
        self.assertEqual(sh(self.repo, "log", "-1", "--format=%s", job.branch), "Jarvis: Dark mode")
        self.assertEqual(sh(self.repo, "log", "-1", "--format=%s", "main"), "start")   # the owner's branch untouched
        self.assertIn("src/theme.css", sh(self.repo, "show", "--name-only", "--format=", commit))
        result = job.undo()
        self.assertEqual((result.restored, result.removed, result.kept), (2, 1, []))
        self.assertEqual(sh(self.repo, "symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual((self.repo / "app.py").read_text(), "owner edit\n")
        self.assertEqual((self.repo / "keep.txt").read_text(), "keep\n")
        self.assertFalse((self.repo / "src").exists())
        self.assertEqual((self.repo / "untracked.txt").read_text(), "mine\n")
        self.assertEqual(sh(self.repo, "status", "--porcelain"), status_before)
        self.assertTrue((self.repo / "node_modules" / "pkg.js").exists())      # ignored: outside Undo
        self.assertEqual(sh(self.repo, "log", "-1", "--format=%s", job.branch), "Jarvis: Dark mode")   # kept
        self.assertFalse((self.repo / "hook-ran.txt").exists())

    def test_undo_leaves_files_the_owner_changed_after_the_job(self) -> None:
        job = self.job()
        job.prepare("X")
        (self.repo / "app.py").write_text("job\n")
        (self.repo / "new.txt").write_text("job\n")
        job.commit("Jarvis: X")
        (self.repo / "app.py").write_text("owner after the job\n")
        result = job.undo()
        self.assertEqual(result.kept, ["app.py"])
        self.assertEqual((self.repo / "app.py").read_text(), "owner after the job\n")
        self.assertFalse((self.repo / "new.txt").exists())

    def test_undo_of_a_stopped_job_keeps_its_work_on_the_branch(self) -> None:
        job = self.job()
        job.prepare("Half done")
        (self.repo / "app.py").write_text("half\n")
        result = job.undo()                                             # no commit: stopped mid-way
        self.assertEqual(result.restored, 1)
        self.assertEqual((self.repo / "app.py").read_text(), "one\n")
        self.assertEqual(sh(self.repo, "show", f"{job.branch}:app.py"), "half")

    def test_a_job_on_a_repo_with_no_commits(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        sh(empty, "init", "-q", "-b", "main")
        (empty / "a.txt").write_text("a\n")
        job = cgit.GitJob(empty, "e1e1e1", self.root / "job2")
        job.prepare("First")
        (empty / "b.txt").write_text("b\n")
        job.undo()
        self.assertFalse((empty / "b.txt").exists())
        self.assertEqual((empty / "a.txt").read_text(), "a\n")

    def test_the_meta_survives_a_restart(self) -> None:
        self.job().prepare("Again")
        again = self.job()
        self.assertTrue(again.ready)
        self.assertTrue(again.branch.startswith("jarvis/again-"))


if __name__ == "__main__":
    unittest.main()
