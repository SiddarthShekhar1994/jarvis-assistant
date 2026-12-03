"""Open a PR from a coding job (PLAN-coder section 5): the plan the confirm card shows, the secret scan, and the push.
Qt-free, no UI. Nothing leaves the PC here until ``open_pr`` is called, and the UI calls that only on the owner's click
on "Push and open the PR".

    plan_pr(folder, branch, base, title, summary, owner_emails) -> PrPlan
        read-only: the GitHub remote (credentials never shown), the commits and files of origin/<base>..branch (what the
        push would send: the remote's own copy of the base, not a local base that may hold unpushed commits; no copy of
        it here: "Fetch <base> first"), a drafted title and body, the secret scan, and a plain-words ``refusal`` when it
        must not go (not a jarvis/ branch, the default or base branch, no commits, no GitHub remote). ``plan.ok`` is
        true only with no refusal and no hit.
    open_pr(plan, runner=None, which=shutil.which) -> PrResult
        ``git push -u origin refs/heads/<branch>:refs/heads/<branch>`` (explicit refspec, never forced) and then
        ``gh pr create``; with no gh on PATH, the compare-page URL for the UI to open. Everything is checked again
        right before the push: the branch name, the remote, the branch tip (the same commits the card showed), and a
        scan of the title and body (the owner may have edited them).

A hit is (file, line, kind) and never holds the matched text: the text of a secret is not in a hit, a log or a repr.
Logs: counts and fixed words only.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from . import policy
from .git import CREATE_NO_WINDOW, GitError, run_git

logger = logging.getLogger(__name__)

NO_REMOTE = "No GitHub remote"
SIGNATURE = "Made by Jarvis with Claude Code."
JARVIS_PREFIX = "jarvis/"
PUSH_TIMEOUT_S = 180.0
GH_TIMEOUT_S = 90.0
MAX_HITS = 200
MAX_COMMITS = 100
MAX_BODY_FILES = 50
_MAX_LINE = 20000                  # one chunk of a line the patterns read
_OVERLAP = 4000                    # a chunk starts this far before the end of the last (a secret on the join is whole in one)
_TOO_LONG = 5_000_000              # a line longer than this is not checked: it blocks the push, with its own words

REFUSE_BRANCH = "Jarvis only opens a PR from its own jarvis/ branch."
REFUSE_NO_BASE = "There is no branch for the PR to go into."
REFUSE_SAME = "That branch is the one the PR would go into, so there is nothing to open."
REFUSE_DEFAULT = "That is the repo's main branch. Jarvis never pushes it."
REFUSE_MISSING = "That branch is not in the project any more."
REFUSE_NO_COMMITS = "There are no commits on the branch yet, so there is nothing to open."
REFUSE_GIT = "Git could not read the project just now."
REFUSE_TOO_MANY = "There are too many commits on the branch for Jarvis to check them all."
REFUSE_FETCH = "Jarvis can't see {base} on GitHub from here, so it can't tell what a push would send. Fetch {base} first."
REFUSE_BASE_MOVED = "GitHub's copy of the base branch changed since the card was drawn. Look at it again."

# What a hit says, in plain words (the kind is the fixed word; nothing of the text itself).
KIND_WORDS = {
    "aws_key": "an AWS key", "github_token": "a GitHub token", "slack_token": "a Slack token",
    "google_key": "a Google key", "api_key": "an API key", "private_key": "a private key",
    "generic_secret": "a password, token or key in the text", "jwt": "a sign-in token",
    "secret_file": "a secret file", "owner_email": "your own email address",
}

_BRANCH_RE = re.compile(r"jarvis/[A-Za-z0-9._/-]{1,150}")
_REF_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/-]{0,150}")
_REMOTE_RE = re.compile(
    r"^(?:(?:https?|ssh|git)://)?(?:[^@/\s]+@)?github\.com[:/]+([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$",
    re.IGNORECASE)
# Kept out of the child's environment (everything else the user's own git and gh setup needs stays).
_DROP_ENV_RE = re.compile(r"^(?:ANTHROPIC|CLAUDE|OPENAI|JARVIS|GOOGLE|AWS|AZURE|SLACK|GEMINI|MISTRAL)_", re.IGNORECASE)

# (kind, pattern). Built from pieces, so this file holds no key of its own.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("generic_secret", re.compile(
        r"(?:api[_-]?key|secret|token|passw(?:or)?d)\w*[\"']?\s*[:=]\s*[\"'][^\"'\s]{12,}[\"']", re.IGNORECASE)),
)


@dataclass(frozen=True)
class SecretHit:
    """Where something looks like a secret. Never the matched text. ``line`` is 0 for a file name. The repr holds the line
    and the kind only (a file's name is the owner's own)."""
    file: str = field(repr=False)
    line: int
    kind: str

    def words(self) -> str:
        if self.kind == "too_long":
            return f"A line in {self.file} is too long to check"
        what = KIND_WORDS.get(self.kind, "a possible secret")
        return f"{self.file}: {what}" if not self.line else f"{self.file}, line {self.line}: {what}"


@dataclass
class PrPlan:
    folder: Path
    branch: str
    base: str
    title: str = ""
    body: str = ""
    remote_display: str = NO_REMOTE          # "github.com/<owner>/<repo>" or NO_REMOTE (never a credential)
    repo: str = ""                           # "<owner>/<repo>" when origin is on github.com
    commits: list[tuple[str, str]] = field(default_factory=list, repr=False)   # (short sha, subject)
    commit_count: int = 0
    files: list[tuple[str, str]] = field(default_factory=list, repr=False)     # (status A/M/D/T, path)
    hits: list[SecretHit] = field(default_factory=list)
    refusal: str = ""
    head: str = ""                           # the branch tip the card was drawn for
    base_sha: str = ""                       # what the commits were counted from: origin/<base> (the local base with no remote)
    owner_emails: tuple[str, ...] = field(default=(), repr=False)

    def __repr__(self) -> str:
        return (f"PrPlan({len(self.commits)} commits, {len(self.files)} files, {len(self.hits)} hits, "
                f"refused={bool(self.refusal)})")

    @property
    def ok(self) -> bool:
        return not self.refusal and not self.hits

    @property
    def blocked(self) -> str:
        """Why the button is off, in plain words ("" when it is on). A hit says where."""
        if self.refusal:
            return self.refusal
        if self.hits:
            first = self.hits[0].words()
            more = f" (and {len(self.hits) - 1} more)" if len(self.hits) > 1 else ""
            if all(hit.kind == "too_long" for hit in self.hits):
                return f"Nothing can be pushed until it is checked. {first}{more}"
            return f"Possible secrets found, so nothing can be pushed. {first}{more}"
        return ""


@dataclass(frozen=True)
class PrResult:
    ok: bool
    url: str = field(default="", repr=False)       # the PR's page, or (kind "compare") GitHub's compare page for the UI to open
    kind: str = ""                 # "pr", "compare" or ""
    reason: str = field(default="", repr=False)    # plain words when not ok
    pushed: bool = False           # the branch is on GitHub (even when the PR itself could not be opened)


# --------------------------------------------------------------------------
# Reading the repo
# --------------------------------------------------------------------------

def display_remote(url: str) -> tuple[str, str]:
    """(``github.com/owner/repo``, ``owner/repo``) from a remote URL, with any user:password@ dropped; or
    (NO_REMOTE, "") for a URL that is empty or not on github.com. The URL itself is never returned."""
    match = _REMOTE_RE.match((url or "").strip())
    if not match:
        return NO_REMOTE, ""
    repo = f"{match.group(1)}/{match.group(2)}"
    return f"github.com/{repo}", repo


def _tool_env() -> dict[str, str]:
    """Blank the provider and Jarvis variables for git and gh (the user's own git and gh sign-in stay)."""
    env = {name: "" for name in os.environ if _DROP_ENV_RE.match(name)}
    env.update({"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"})
    return env


def _git_text(folder: Path, *args: str, extra: dict[str, str] | None = None) -> tuple[int, str]:
    done = run_git(folder, *args, extra=extra, check=False, timeout=120.0)
    return done.returncode, done.stdout.decode("utf-8", errors="replace").strip()


def _verify(folder: Path, ref: str) -> str:
    """The commit a full ref name points to, or ""."""
    code, out = _git_text(folder, "rev-parse", "--verify", "-q", ref + "^{commit}")
    return out if code == 0 else ""


def _default_branch(folder: Path) -> str:
    code, out = _git_text(folder, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD")
    return out.split("/", 1)[1] if code == 0 and "/" in out else ""


def _remote_url(folder: Path) -> str:
    code, out = _git_text(folder, "config", "--get", "remote.origin.url")      # as written, before any insteadOf
    return out if code == 0 else ""


# --------------------------------------------------------------------------
# The secret scan
# --------------------------------------------------------------------------

def _line_kinds(text: str, emails: Sequence[str]) -> list[str]:
    """What looks like a secret in ONE line, all of it: a long line is read in overlapping chunks (the patterns can
    backtrack, so each stays short), and a line past _TOO_LONG is a hit of its own ("too_long": too long to check)."""
    if len(text) > _TOO_LONG:
        return ["too_long"]
    found: set[str] = set()
    start = 0
    while True:
        chunk = text[start:start + _MAX_LINE]
        found.update(kind for kind, pattern in _PATTERNS if pattern.search(chunk))
        if start + _MAX_LINE >= len(text):
            break
        start += _MAX_LINE - _OVERLAP
    kinds = [kind for kind, _pattern in _PATTERNS if kind in found]
    lowered = text.casefold()
    if any(email in lowered for email in emails):
        kinds.append("owner_email")
    return kinds


def _emails(owner_emails: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted({e.strip().casefold() for e in owner_emails if e and "@" in e.strip()}))


def scan_text(label: str, text: str, owner_emails: Iterable[str] = ()) -> list[SecretHit]:
    """Hits in free text (the PR's title and body). ``label`` stands where a file name would."""
    emails = _emails(owner_emails)
    hits: list[SecretHit] = []
    for number, line in enumerate(text.split("\n"), 1):
        hits.extend(SecretHit(label, number, kind) for kind in _line_kinds(line, emails))
    return hits[:MAX_HITS]


def scan_diff(diff: bytes, owner_emails: Iterable[str] = ()) -> list[SecretHit]:
    """Hits in the added lines of a ``git diff -U0`` (file and new line number, kind)."""
    emails = _emails(owner_emails)
    hits: list[SecretHit] = []
    seen: set[tuple[str, int, str]] = set()
    name = "(a file)"
    in_hunk = False
    line_no = 0
    for raw in diff.split(b"\n"):
        if raw.startswith(b"diff --git "):
            in_hunk = False
            rest = raw[len(b"diff --git "):].decode("utf-8", errors="replace").rstrip("\r")
            name = "(a file)"
            if rest.startswith("a/") and (len(rest) - 5) % 2 == 0 and (len(rest) - 5) > 0:
                size = (len(rest) - 5) // 2
                path = rest[2:2 + size]
                if rest == f"a/{path} b/{path}":
                    name = path
            continue
        if raw.startswith(b"@@ "):
            match = re.match(rb"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", raw)
            if match:
                in_hunk = True
                line_no = int(match.group(1)) - 1
            continue
        if in_hunk and raw.startswith(b"+"):
            line_no += 1
            text = raw[1:].decode("utf-8", errors="replace").rstrip("\r")
            for kind in _line_kinds(text, emails):
                key = (name, line_no, kind)
                if key not in seen:
                    seen.add(key)
                    hits.append(SecretHit(name, line_no, kind))
                    if len(hits) >= MAX_HITS:
                        return hits
    return hits


def scan_names(files: Iterable[tuple[str, str]]) -> list[SecretHit]:
    """Secret files in the change list (a deleted file is no leak)."""
    return [SecretHit(path, 0, "secret_file") for status, path in files
            if status != "D" and policy.is_secret(path.replace("\\", "/").rsplit("/", 1)[-1])]


# --------------------------------------------------------------------------
# The plan
# --------------------------------------------------------------------------

def _draft(title: str, summary: str, files: list[tuple[str, str]], fallback: str) -> tuple[str, str]:
    heading = " ".join((title or "").split())[:200] or fallback
    parts = [(summary or "").strip()[:4000]]
    if files:
        rows = [f"- `{path}`" for _, path in files[:MAX_BODY_FILES]]
        if len(files) > MAX_BODY_FILES:
            rows.append(f"- and {len(files) - MAX_BODY_FILES} more")
        parts.append("Files changed:\n" + "\n".join(rows))
    parts.append(SIGNATURE)
    return heading, "\n\n".join(part for part in parts if part)


def plan_pr(folder: Path | str, branch: str, base: str, title: str, summary: str,
            owner_emails: Iterable[str] = ()) -> PrPlan:
    """Read-only. Never raises for a git problem: ``refusal`` says it in plain words."""
    path = Path(folder)
    emails = tuple(owner_emails)
    plan = PrPlan(folder=path, branch=branch or "", base=base or "", owner_emails=emails)
    plan.title, plan.body = _draft(title, summary, [], (branch or "").rsplit("/", 1)[-1])
    try:
        _fill(plan, title, summary)
    except GitError:
        plan.refusal = plan.refusal or REFUSE_GIT
    logger.info("Coder: PR plan (%d commits, %d files, %d hits, refused=%s)", plan.commit_count, len(plan.files),
                len(plan.hits), bool(plan.refusal))
    return plan


def _fill(plan: PrPlan, title: str, summary: str) -> None:
    folder, branch, base = plan.folder, plan.branch, plan.base
    plan.remote_display, plan.repo = display_remote(_remote_url(folder))
    if not _BRANCH_RE.fullmatch(branch) or ".." in branch or branch.endswith((".lock", "/", ".")):
        plan.refusal = REFUSE_BRANCH
        return
    if not base or not _REF_RE.fullmatch(base) or ".." in base:
        plan.refusal = REFUSE_NO_BASE
        return
    if branch == base:
        plan.refusal = REFUSE_SAME
        return
    if branch == _default_branch(folder):
        plan.refusal = REFUSE_DEFAULT
        return
    head = _verify(folder, f"refs/heads/{branch}")
    if not head:
        plan.refusal = REFUSE_MISSING
        return
    # The push sends every commit the remote lacks, so the card lists and scans what the remote lacks: the branch against
    # GitHub's own copy of the base (origin/<base>), not against the local base, which can hold commits never pushed.
    # With no copy of it here, nothing is offered ("Fetch <base> first"): the commits that would go up are not known.
    if plan.remote_display == NO_REMOTE:
        base_sha = _verify(folder, f"refs/heads/{base}")          # (no push can happen: the card says why at the end)
        if not base_sha:
            plan.refusal = REFUSE_MISSING
            return
    else:
        base_sha = _verify(folder, f"refs/remotes/origin/{base}")
        if not base_sha:
            plan.refusal = REFUSE_FETCH.format(base=base)
            return
    plan.head, plan.base_sha = head, base_sha
    code, merge_base = _git_text(folder, "merge-base", base_sha, head)
    start = merge_base if code == 0 and merge_base else base_sha
    code, log = _git_text(folder, "log", "--no-decorate", f"--max-count={MAX_COMMITS}", "--format=%h%x1f%s%x1e",
                          f"{base_sha}..{head}")
    if code == 0:
        for entry in log.split("\x1e"):
            entry = entry.strip()
            if entry:
                short, _, subject = entry.partition("\x1f")
                plan.commits.append((short, subject))
    code, count = _git_text(folder, "rev-list", "--count", f"{base_sha}..{head}")
    plan.commit_count = int(count) if code == 0 and count.isdigit() else len(plan.commits)
    quiet = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.quotepath", "GIT_CONFIG_VALUE_0": "false"}
    status = run_git(folder, "diff", "--name-status", "-z", "--no-renames", start, head, "--", extra=quiet,
                     check=False, timeout=120.0)
    if status.returncode == 0:
        parts = [part.decode("utf-8", errors="replace") for part in status.stdout.split(b"\0") if part]
        plan.files = [(parts[i][:1], parts[i + 1]) for i in range(0, len(parts) - 1, 2)]
    plan.title, plan.body = _draft(title, summary, plan.files, branch.rsplit("/", 1)[-1])
    if plan.commit_count == 0:
        plan.refusal = REFUSE_NO_COMMITS
        return
    diff = run_git(folder, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "-U0", start, head,
                   "--", extra=quiet, check=False, timeout=180.0)
    hits = scan_names(plan.files)
    if diff.returncode == 0:
        hits.extend(scan_diff(diff.stdout, plan.owner_emails))
    else:
        plan.refusal = REFUSE_GIT              # a scan that did not run is not a clean scan
    # Each commit's own added lines too: a secret added in one commit and removed in the next is no longer in the net
    # diff, but it is in the history the push would send.
    if plan.commit_count > MAX_COMMITS:
        plan.refusal = REFUSE_TOO_MANY         # the history scan reads this many commits: more is not a scanned push
    history = run_git(folder, "log", "-p", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "-U0",
                      "--format=", f"--max-count={MAX_COMMITS}", f"{base_sha}..{head}", "--", extra=quiet, check=False,
                      timeout=180.0)
    if history.returncode == 0:
        seen = {(hit.file, hit.line, hit.kind) for hit in hits}
        for hit in scan_diff(history.stdout, plan.owner_emails):
            if (hit.file, hit.line, hit.kind) not in seen:
                seen.add((hit.file, hit.line, hit.kind))
                hits.append(hit)
    else:
        plan.refusal = REFUSE_GIT
    plan.hits = hits[:MAX_HITS]
    if plan.remote_display == NO_REMOTE and not plan.refusal:
        plan.refusal = NO_REMOTE


# --------------------------------------------------------------------------
# The push
# --------------------------------------------------------------------------

Runner = Callable[[list[str], Path, float, dict[str, str]], tuple[int, str]]


def _run_tool(argv: list[str], cwd: Path, timeout: float, env: dict[str, str]) -> tuple[int, str]:
    """(exit code, stdout) of a program, no window, no stdin. OSError and TimeoutExpired go to the caller."""
    full = dict(os.environ)
    full.update(env)
    done = subprocess.run(argv, cwd=str(cwd), env=full, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                          creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
    return done.returncode, done.stdout.decode("utf-8", errors="replace")


def compare_url(repo: str, base: str, branch: str) -> str:
    return f"https://github.com/{repo}/compare/{quote(base, safe='/')}...{quote(branch, safe='/')}"


def _push_reason(code: int, stderr: bytes) -> str:
    text = stderr.decode("utf-8", errors="replace").casefold()
    if "non-fast-forward" in text or "rejected" in text:
        return "GitHub refused the push because that branch is already there with other work on it. Nothing was forced."
    if any(word in text for word in ("authentication", "could not read username", "permission", "denied", "403")):
        return "GitHub did not accept the sign-in or permission for this push. Nothing was pushed."
    if any(word in text for word in ("could not resolve", "unable to access", "connection", "timed out")):
        return "Jarvis could not reach GitHub. Nothing was pushed."
    return "The push did not go through. Nothing was opened."


def _safe_gh(which: Callable[[str], str | None], folder: Path) -> str:
    found = which("gh")
    if not found:
        return ""
    path = Path(found)
    if not path.is_absolute() or policy.inside(policy._real(path), policy._real(folder)):
        return ""                             # a gh inside the project is the project's, not the owner's
    return str(path)


def open_pr(plan: PrPlan, runner: Runner | None = None,
            which: Callable[[str], str | None] = shutil.which) -> PrResult:
    """Push the branch and open the PR. Call only on the owner's click on the confirm card."""
    run = runner or _run_tool
    if plan.refusal:
        return PrResult(False, reason=plan.refusal)
    if plan.hits:
        return PrResult(False, reason=plan.blocked)
    folder, branch, base = plan.folder, plan.branch, plan.base
    # Checked again right before pushing.
    if not _BRANCH_RE.fullmatch(branch) or ".." in branch or branch.endswith((".lock", "/", ".")):
        return PrResult(False, reason=REFUSE_BRANCH)
    if not _REF_RE.fullmatch(base or "") or branch == base:
        return PrResult(False, reason=REFUSE_SAME if branch == base else REFUSE_NO_BASE)
    try:
        if branch == _default_branch(folder):
            return PrResult(False, reason=REFUSE_DEFAULT)
        remote, repo = display_remote(_remote_url(folder))
        if not repo or repo != plan.repo:
            return PrResult(False, reason=NO_REMOTE if not repo else "The project's remote changed since the card was "
                                                                    "drawn. Look at it again.")
        if _verify(folder, f"refs/heads/{branch}") != plan.head:
            return PrResult(False, reason="The branch changed since the card was drawn. Look at it again.")
        # What the card counted from is still what the push would be measured against.
        base_ref = f"refs/remotes/origin/{base}" if plan.remote_display != NO_REMOTE else f"refs/heads/{base}"
        if not plan.base_sha or _verify(folder, base_ref) != plan.base_sha:
            return PrResult(False, reason=REFUSE_BASE_MOVED)
    except GitError:
        return PrResult(False, reason=REFUSE_GIT)
    text_hits = (scan_text("title", plan.title, plan.owner_emails) + scan_text("description", plan.body, plan.owner_emails))
    if text_hits:
        first = text_hits[0].words()
        return PrResult(False, reason=f"Possible secrets found in the PR text, so nothing was pushed. {first}")
    # The push: an explicit refspec for this one branch, never forced.
    refspec = f"refs/heads/{branch}:refs/heads/{branch}"
    try:
        done = run_git(folder, "push", "-u", "origin", refspec, extra=_tool_env(), check=False, timeout=PUSH_TIMEOUT_S)
    except GitError as exc:
        logger.info("Coder: PR push failed (%s)", exc.code)
        return PrResult(False, reason="Git did not answer in time. Nothing was pushed." if exc.code == "git_timeout"
                        else "Git is not available. Nothing was pushed.")
    if done.returncode != 0:
        logger.info("Coder: PR push refused (status %d)", done.returncode)
        return PrResult(False, reason=_push_reason(done.returncode, done.stderr))
    logger.info("Coder: PR branch pushed")
    page = compare_url(repo, base, branch)
    gh = _safe_gh(which, folder)
    if not gh:
        return PrResult(True, url=page, kind="compare", pushed=True)
    handle, name = tempfile.mkstemp(prefix="jarvis-pr-", suffix=".md")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
            out.write(plan.body)
        argv = [gh, "pr", "create", "--repo", repo, "--base", base, "--head", branch,
                "--title", " ".join(plan.title.split()), "--body-file", name]
        try:
            code, stdout = run(argv, folder, GH_TIMEOUT_S, _tool_env())
        except (OSError, subprocess.TimeoutExpired):
            code, stdout = -1, ""
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    url = lines[-1] if lines and re.fullmatch(r"https://\S+", lines[-1]) else ""
    if code == 0:
        logger.info("Coder: PR opened")
        return PrResult(True, url=url or page, kind="pr" if url else "compare", pushed=True)
    logger.info("Coder: gh pr create failed (status %d)", code)
    return PrResult(False, url=page, kind="compare", pushed=True,
                    reason="The branch is on GitHub, but the pull request could not be opened from here. "
                           "GitHub's page can finish it.")
