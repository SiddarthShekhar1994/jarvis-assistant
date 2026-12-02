"""Undo for a coding job (PLAN-coder section 4): a checkpoint of the whole folder before the first turn, the job on
its own branch, and Undo that puts every file back exactly as it was. Only git plumbing is used (read-tree, write-tree,
commit-tree, update-ref, symbolic-ref, checkout-index), with hooks and fsmonitor switched off, so nothing from the
repo itself ever runs: no hook on the checkpoint, the branch switch, the commit or Undo.

    probe(folder) -> GitInfo                   is it the top of a git repo; branch; uncommitted files; GitHub remote
    GitJob(folder, job_id, data_dir)
        prepare(title) -> str                  checkpoint (refs/jarvis/checkpoints/<job>, the owner's staged state
                                               too) and the branch jarvis/<slug>; the owner's files are not touched
        changed() -> list[(status, path)]      what differs from the checkpoint now
        counts(path) -> (added, removed)       one file against the checkpoint
        commit(message, kind="done")           the job's files committed on its branch (no hook runs); "done" also
                                               remembers the end state for Undo's "changed since"
        undo() -> UndoResult                   back to the owner's branch, every file the job changed put back, files
                                               it made removed, the owner's staged state back; files the owner
                                               changed after the job are left as they are. The job's work stays
                                               committed on its branch first, so nothing is lost.

Logs: counts and fixed words only.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

CREATE_NO_WINDOW = 0x08000000
GIT_TIMEOUT_S = 60.0
JARVIS_NAME, JARVIS_EMAIL = "Jarvis", "jarvis@localhost.invalid"
_SAFE = ("-c", "core.hooksPath=NUL", "-c", "core.fsmonitor=false", "-c", "core.pager=", "-c", "advice.detachedHead=false",
         "-c", "gc.auto=0")


class GitError(Exception):
    """A git step failed; ``code`` is a fixed word for the log and the card."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class GitInfo:
    repo: bool = False             # the folder is the top of a git repo (Undo works)
    inside_repo: bool = False      # the folder is inside a repo but not its top (Undo off)
    branch: str = ""
    detached: bool = False
    dirty: int = 0                 # uncommitted files (staged, changed or new)
    remote: str = ""               # "owner/repo" when origin is on github.com
    has_commits: bool = False


@dataclass
class UndoResult:
    restored: int = 0
    removed: int = 0
    kept: list[str] = field(default_factory=list)   # changed by the owner after the job: left as they are


def _env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"})
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(name, None)
    if extra:
        env.update(extra)
    return env


def run_git(folder: Path, *args: str, extra: dict[str, str] | None = None, stdin: bytes | None = None,
            check: bool = True, timeout: float = GIT_TIMEOUT_S) -> subprocess.CompletedProcess[bytes]:
    flags = CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        done = subprocess.run(["git", *_SAFE, *args], cwd=str(folder), env=_env(extra), input=stdin,
                              capture_output=True, timeout=timeout, creationflags=flags)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError("git_missing" if isinstance(exc, FileNotFoundError) else "git_timeout") from None
    if check and done.returncode != 0:
        raise GitError(f"git_{args[0]}" if args else "git")
    return done


def _out(done: subprocess.CompletedProcess[bytes]) -> str:
    return done.stdout.decode("utf-8", errors="replace").strip()


def probe(folder: Path | str) -> GitInfo:
    path = Path(folder)
    try:
        top = run_git(path, "rev-parse", "--show-toplevel", check=False)
    except GitError:
        return GitInfo()
    if top.returncode != 0:
        return GitInfo()
    top_path = _out(top)
    if os.path.normcase(os.path.realpath(top_path)) != os.path.normcase(os.path.realpath(str(path))):
        return GitInfo(inside_repo=True)
    branch = _out(run_git(path, "symbolic-ref", "--short", "-q", "HEAD", check=False))
    has_commits = run_git(path, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode == 0
    status = run_git(path, "status", "--porcelain=v1", "-z", "--untracked-files=normal", check=False)
    dirty = len([entry for entry in status.stdout.split(b"\0") if entry.strip()]) if status.returncode == 0 else 0
    url = _out(run_git(path, "remote", "get-url", "origin", check=False))
    match = re.search(r"github\.com[:/]+([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$", url)
    return GitInfo(repo=True, branch=branch, detached=not branch, dirty=dirty, remote=match.group(1) if match else "",
                   has_commits=has_commits)


def slug(title: str, job_id: str) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")[:32].strip("-")
    return f"{words or 'job'}-{job_id[:6]}"


class GitJob:
    def __init__(self, folder: Path | str, job_id: str, data_dir: Path | str) -> None:
        self.folder = Path(os.path.realpath(str(folder)))
        self.job_id = job_id
        self.meta_file = Path(data_dir) / "git.json"
        self._lock = threading.Lock()
        self.meta: dict[str, str] = {}
        if self.meta_file.is_file():
            try:
                self.meta = json.loads(self.meta_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.meta = {}

    def __repr__(self) -> str:
        return f"GitJob({self.job_id})"

    @property
    def branch(self) -> str:
        return self.meta.get("branch", "")

    @property
    def ready(self) -> bool:
        return bool(self.meta.get("checkpoint"))

    # ---- helpers ----------------------------------------------------------------------------------------------------

    def _git(self, *args: str, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return run_git(self.folder, *args, **kwargs)  # type: ignore[arg-type]

    def _ident(self) -> dict[str, str]:
        return {"GIT_AUTHOR_NAME": JARVIS_NAME, "GIT_AUTHOR_EMAIL": JARVIS_EMAIL, "GIT_COMMITTER_NAME": JARVIS_NAME,
                "GIT_COMMITTER_EMAIL": JARVIS_EMAIL}

    def _owner_ident(self) -> dict[str, str]:
        name = _out(self._git("config", "user.name", check=False))
        email = _out(self._git("config", "user.email", check=False))
        if not name or not email:
            return self._ident()
        return {}

    def _snapshot_tree(self, base: str = "") -> str:
        """The whole working tree as git would add it (ignored files left out), as a tree, without touching the
        owner's index: a temporary index file."""
        with tempfile.TemporaryDirectory(prefix="jarvis-index-") as holder:
            extra = {"GIT_INDEX_FILE": str(Path(holder) / "index")}
            if base:
                self._git("read-tree", base, extra=extra)
            self._git("add", "-A", "--", ".", extra=extra, timeout=300)
            return _out(self._git("write-tree", extra=extra))

    def _tree_with(self, paths: list[str], base: str) -> str:
        """``base``'s tree with only ``paths`` taken from the working tree as they are now (added, changed or gone)."""
        with tempfile.TemporaryDirectory(prefix="jarvis-index-") as holder:
            extra = {"GIT_INDEX_FILE": str(Path(holder) / "index")}
            if base:
                self._git("read-tree", base, extra=extra)
            listing = "\0".join(paths).encode("utf-8") + b"\0"
            self._git("update-index", "--add", "--remove", "-z", "--stdin", extra=extra, stdin=listing, timeout=300)
            return _out(self._git("write-tree", extra=extra))

    def _save(self) -> None:
        self.meta_file.parent.mkdir(parents=True, exist_ok=True)
        self.meta_file.write_text(json.dumps(self.meta), encoding="utf-8")

    # ---- the start --------------------------------------------------------------------------------------------------

    def prepare(self, title: str) -> str:
        """Checkpoint, then the job's branch. Returns the branch name. GitError when the repo is mid-merge or git
        fails (the job then does not start)."""
        with self._lock:
            head = _out(self._git("rev-parse", "--verify", "-q", "HEAD", check=False))
            branch = _out(self._git("symbolic-ref", "--short", "-q", "HEAD", check=False))
            try:
                index_tree = _out(self._git("write-tree"))          # the owner's staged state (fails mid-merge)
            except GitError:
                raise GitError("unmerged") from None
            tree = self._snapshot_tree(head)
            parents = ["-p", head] if head else []
            checkpoint = _out(self._git("commit-tree", tree, *parents, "-m", f"Jarvis checkpoint before job {self.job_id}",
                                        extra=self._ident()))
            index_commit = _out(self._git("commit-tree", index_tree, *parents, "-m", "Jarvis: the owner's staged state",
                                          extra=self._ident()))
            self._git("update-ref", f"refs/jarvis/checkpoints/{self.job_id}", checkpoint)
            self._git("update-ref", f"refs/jarvis/index/{self.job_id}", index_commit)
            name = "jarvis/" + slug(title, self.job_id)
            while self._git("rev-parse", "--verify", "-q", f"refs/heads/{name}", check=False).returncode == 0:
                name += "-x"
            if head:
                self._git("update-ref", f"refs/heads/{name}", head)
            self._git("symbolic-ref", "HEAD", f"refs/heads/{name}")     # the files stay exactly as they are
            self.meta = {"checkpoint": checkpoint, "index": index_commit, "branch": name, "from_branch": branch,
                         "from_head": head}
            self._save()
            logger.info("Coder: checkpoint made for job %s", self.job_id)
            return name

    # ---- during and after -------------------------------------------------------------------------------------------

    def changed(self) -> list[tuple[str, str]]:
        if not self.ready:
            return []
        now = self._snapshot_tree(self.meta["checkpoint"])
        done = self._git("diff-tree", "-r", "-z", "--no-renames", "--name-status", self.meta["checkpoint"] + "^{tree}",
                         now)
        parts = [part.decode("utf-8", errors="replace") for part in done.stdout.split(b"\0") if part]
        return [(parts[i], parts[i + 1]) for i in range(0, len(parts) - 1, 2)]

    def counts(self, path: str) -> tuple[int, int]:
        """(added, removed) lines of ``path`` (relative, forward slashes) against the checkpoint."""
        if not self.ready:
            return (0, 0)
        import difflib

        old = self._git("cat-file", "blob", f"{self.meta['checkpoint']}:{path}", check=False)
        before = old.stdout.decode("utf-8", errors="replace").splitlines() if old.returncode == 0 else []
        try:
            after = (self.folder / path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            after = []
        added = removed = 0
        for line in difflib.unified_diff(before, after, n=0, lineterm=""):
            if line.startswith(("+++", "---")):
                continue
            added += line.startswith("+")
            removed += line.startswith("-")
        return added, removed

    def commit(self, message: str, kind: str = "done") -> str:
        """The job's changed files committed on its branch with plumbing (no hook runs). ``kind`` "done" also keeps
        the end state for Undo. Returns the commit, or "" when nothing changed."""
        if not self.ready:
            return ""
        with self._lock:
            changed = self.changed()
            if not changed:
                if kind == "done":
                    self.meta["end"] = self._snapshot_tree(self.meta["checkpoint"])
                    self._save()
                return ""
            paths = [path for _, path in changed]
            head = _out(self._git("rev-parse", "--verify", "-q", "HEAD", check=False))
            tree = self._tree_with(paths, head)
            listing = "\0".join(paths).encode("utf-8") + b"\0"
            parents = ["-p", head] if head else []
            commit = _out(self._git("commit-tree", tree, *parents, "-m", message, extra=self._owner_ident()))
            self._git("update-ref", "HEAD", commit)
            # The owner's index follows the branch for these files only (their own staged work elsewhere stays).
            self._git("reset", "-q", "--pathspec-from-file=-", "--pathspec-file-nul", stdin=listing, check=False)
            if kind == "done":
                self.meta["end"] = self._snapshot_tree(self.meta["checkpoint"])
                self._save()
            logger.info("Coder: job %s committed (%d files, %s)", self.job_id, len(paths), kind)
            return commit

    def undo(self) -> UndoResult:
        if not self.ready:
            raise GitError("no_checkpoint")
        with self._lock:
            checkpoint = self.meta["checkpoint"]
            now = self._snapshot_tree(checkpoint)
            # 1. Nothing is lost: the job's files as they are now go on the job's branch first (only the job's files:
            #    the owner's own uncommitted work never lands on it).
            diff = self._git("diff-tree", "-r", "-z", "--no-renames", "--name-status", checkpoint + "^{tree}", now)
            parts = [part.decode("utf-8", errors="replace") for part in diff.stdout.split(b"\0") if part]
            changed = [(parts[i], parts[i + 1]) for i in range(0, len(parts) - 1, 2)]
            branch_ref = f"refs/heads/{self.meta['branch']}"
            tip = _out(self._git("rev-parse", "--verify", "-q", branch_ref, check=False)) or self.meta.get("from_head", "")
            if changed:
                tree = self._tree_with([path for _, path in changed], tip)
                tip_tree = _out(self._git("rev-parse", "--verify", "-q", tip + "^{tree}", check=False)) if tip else ""
                if tree != tip_tree:
                    parents = ["-p", tip] if tip else []
                    kept = _out(self._git("commit-tree", tree, *parents, "-m", "Jarvis: the job's work, kept before Undo",
                                          extra=self._ident()))
                    self._git("update-ref", branch_ref, kept)
            # 2. What the job changed, less what the owner changed after the job ended.
            since: set[str] = set()
            if self.meta.get("end"):
                after = self._git("diff-tree", "-r", "-z", "--no-renames", "--name-only", self.meta["end"], now)
                since = {part.decode("utf-8", errors="replace") for part in after.stdout.split(b"\0") if part}
            result = UndoResult(kept=sorted(path for _, path in changed if path in since))
            restore = [path for status, path in changed if path not in since and status != "A"]
            remove = [path for status, path in changed if path not in since and status == "A"]
            # 3. HEAD back to the owner's branch (or commit), files untouched so far.
            if self.meta.get("from_branch"):
                self._git("symbolic-ref", "HEAD", f"refs/heads/{self.meta['from_branch']}")
            elif self.meta.get("from_head"):
                self._git("update-ref", "--no-deref", "HEAD", self.meta["from_head"])
            # 4. The files back from the checkpoint (git's own checkout, so line endings come out as before).
            if restore:
                with tempfile.TemporaryDirectory(prefix="jarvis-index-") as holder:
                    extra = {"GIT_INDEX_FILE": str(Path(holder) / "index")}
                    self._git("read-tree", checkpoint, extra=extra)
                    listing = "\0".join(restore).encode("utf-8") + b"\0"
                    self._git("checkout-index", "-f", "-z", "--stdin", extra=extra, stdin=listing)
                result.restored = len(restore)
            for path in remove:
                target = self.folder / path
                try:
                    if target.is_file() or target.is_symlink():
                        target.unlink()
                        result.removed += 1
                except OSError:
                    result.kept.append(path)
            _prune_empty_dirs(self.folder, remove)
            # 5. The owner's staged state back.
            self._git("read-tree", self.meta["index"] + "^{tree}")
            self.meta["undone"] = "1"
            self._save()
            logger.info("Coder: job %s undone (%d restored, %d removed, %d kept)", self.job_id, result.restored,
                        result.removed, len(result.kept))
            return result


def _prune_empty_dirs(folder: Path, removed: list[str]) -> None:
    for path in sorted({str(Path(p).parent) for p in removed}, key=len, reverse=True):
        current = folder / path
        while current != folder and current.is_dir():
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent
