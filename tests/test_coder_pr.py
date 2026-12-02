"""coder.pr (PLAN-coder part 6): the plan the confirm card shows, the secret scan and the push, on throwaway git repos.
The remote is a local bare repo: origin's URL is written as a GitHub URL and ``url.<bare>.insteadOf`` makes git push to
the bare folder, so nothing leaves the temp folder. gh is an injected runner that records its argv."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from briefing_reader.coder import pr

GITHUB_URL = "https://github.com/example/demo.git"
OWNER_EMAIL = "owner.person@example.com"
PR_URL = "https://github.com/example/demo/pull/7"


def sh(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args], cwd=folder,
                          capture_output=True, check=True)
    return done.stdout.decode().strip()


def rmtree_force(path: Path) -> None:
    """Remove a folder with git's read-only object files in it (a push makes them in the bare repo)."""
    def fix(func: object, target: str, _error: BaseException) -> None:
        try:
            os.chmod(target, 0o700)
            func(target)  # type: ignore[operator]
        except OSError:
            pass

    shutil.rmtree(path, onexc=fix)


def fake_secrets() -> dict[str, str]:
    """One fake value per kind, built here so the repo holds no literal key."""
    return {
        "aws_key": "key_id = " + "AK" + "IA" + "A" * 16,
        "github_token": "t = " + "gh" + "p_" + "a" * 36,
        "slack_token": "t = " + "xox" + "b-" + "1" * 12,
        "google_key": "k = " + "AI" + "za" + "A" * 35,
        "api_key": "k = " + "sk" + "-" + "A" * 24,
        "private_key": "-----BEGIN " + "RSA " + "PRIVATE" + " KEY-----",
        "generic_secret": "password" + " = " + '"' + "x" * 16 + '"',
        "jwt": "t = " + "eyJ" + "A" * 10 + ".eyJ" + "B" * 10 + "." + "C" * 10,
    }


@unittest.skipUnless(shutil.which("git"), "git not installed")
class PrTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="coder-pr-"))
        self.repo = Path(os.path.realpath(self.root / "proj"))
        self.repo.mkdir()
        self.bare = self.root / "remote.git"
        sh(self.root, "init", "-q", "--bare", str(self.bare))
        sh(self.repo, "init", "-q", "-b", "main")
        (self.repo / "app.py").write_text("one\ntwo\n")
        sh(self.repo, "add", "-A")
        sh(self.repo, "commit", "-qm", "start")
        sh(self.repo, "remote", "add", "origin", GITHUB_URL)
        sh(self.repo, "config", f"url.{self.bare.as_posix()}.insteadOf", GITHUB_URL)
        sh(self.repo, "push", "-q", "origin", "main")          # GitHub has main, and so does origin/main here (as after a fetch)
        self.branch = "jarvis/dark-mode-abc123"

    def tearDown(self) -> None:
        rmtree_force(self.root)

    def work(self, files: dict[str, str] | None = None, branch: str | None = None) -> str:
        """The job's branch with one commit of ``files`` on it."""
        branch = branch or self.branch
        sh(self.repo, "checkout", "-q", "-b", branch)
        for name, text in (files or {"app.py": "one\ntwo\nthree\n"}).items():
            target = self.repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        sh(self.repo, "add", "-A")
        sh(self.repo, "commit", "-qm", "Add dark mode")
        return branch

    def plan(self, **kwargs: object) -> pr.PrPlan:
        args: dict[str, object] = {"branch": self.branch, "base": "main", "title": "Dark mode",
                                   "summary": "Added a dark theme.", "owner_emails": [OWNER_EMAIL]}
        args.update(kwargs)
        return pr.plan_pr(self.repo, **args)  # type: ignore[arg-type]

    def remote_refs(self) -> list[str]:
        out = sh(self.bare, "for-each-ref", "--format=%(refname)")
        return [ref for ref in out.splitlines() if ref != "refs/heads/main"] if out else []     # (main was there at the start)

    # ---- the plan ---------------------------------------------------------------------------------------------------

    def test_clean_plan_lists_remote_commits_files_and_drafts_text(self) -> None:
        self.work({"app.py": "one\ntwo\nthree\n", "docs/new.md": "hello\n"})
        plan = self.plan()
        self.assertTrue(plan.ok, plan.blocked)
        self.assertEqual(plan.remote_display, "github.com/example/demo")
        self.assertEqual(plan.repo, "example/demo")
        self.assertEqual([subject for _, subject in plan.commits], ["Add dark mode"])
        self.assertEqual(plan.commit_count, 1)
        self.assertEqual(sorted(plan.files), [("A", "docs/new.md"), ("M", "app.py")])
        self.assertEqual(plan.title, "Dark mode")
        self.assertIn("Added a dark theme.", plan.body)
        self.assertIn("`docs/new.md`", plan.body)
        self.assertTrue(plan.body.rstrip().endswith("Made by Jarvis with Claude Code."))
        self.assertEqual(plan.blocked, "")
        self.assertNotIn("Add dark mode", repr(plan))

    def test_display_remote_drops_credentials_and_non_github(self) -> None:
        pw = "s3cret" + "pw"
        for url in (f"https://user:{pw}@github.com/example/demo.git", f"https://{pw}@github.com/example/demo",
                    "git@github.com:example/demo.git", "ssh://git@github.com/example/demo.git",
                    "https://github.com/example/demo/"):
            display, repo = pr.display_remote(url)
            self.assertEqual((display, repo), ("github.com/example/demo", "example/demo"), url)
        for url in ("", "https://gitlab.com/example/demo.git", "https://github.com.evil.example/example/demo",
                    "https://evil.example/github.com/example/demo", "C:/some/folder.git"):
            self.assertEqual(pr.display_remote(url), (pr.NO_REMOTE, ""), url)

    def test_credentials_in_origin_never_reach_the_plan(self) -> None:
        pw = "s3cret" + "pw"
        sh(self.repo, "remote", "set-url", "origin", f"https://user:{pw}@github.com/example/demo.git")
        self.work()
        plan = self.plan()
        self.assertEqual(plan.remote_display, "github.com/example/demo")
        shown = " ".join([repr(plan), plan.remote_display, plan.repo, plan.title, plan.body, plan.blocked, plan.refusal])
        self.assertNotIn(pw, shown)
        self.assertNotIn("user:", shown)

    def test_no_remote_and_non_github_remote(self) -> None:
        self.work()
        sh(self.repo, "remote", "set-url", "origin", "https://gitlab.com/example/demo.git")
        plan = self.plan()
        self.assertEqual((plan.remote_display, plan.refusal, plan.ok), (pr.NO_REMOTE, pr.NO_REMOTE, False))
        sh(self.repo, "remote", "remove", "origin")
        plan = self.plan()
        self.assertEqual((plan.remote_display, plan.refusal, plan.ok), (pr.NO_REMOTE, pr.NO_REMOTE, False))
        self.assertFalse(pr.open_pr(plan, runner=self.no_gh).ok)

    def test_refusals(self) -> None:
        self.work()
        self.assertEqual(self.plan(branch="main").refusal, pr.REFUSE_BRANCH)
        self.assertEqual(self.plan(branch="feature/x").refusal, pr.REFUSE_BRANCH)
        self.assertEqual(self.plan(branch="jarvis/../main").refusal, pr.REFUSE_BRANCH)
        self.assertEqual(self.plan(branch="+jarvis/x").refusal, pr.REFUSE_BRANCH)
        self.assertEqual(self.plan(base="").refusal, pr.REFUSE_NO_BASE)
        self.assertEqual(self.plan(base="-bad").refusal, pr.REFUSE_NO_BASE)
        self.assertEqual(self.plan(base=self.branch).refusal, pr.REFUSE_SAME)
        self.assertEqual(self.plan(branch="jarvis/gone").refusal, pr.REFUSE_MISSING)
        sh(self.repo, "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/origin/{self.branch}")
        self.assertEqual(self.plan().refusal, pr.REFUSE_DEFAULT)

    def test_no_commits(self) -> None:
        sh(self.repo, "branch", "jarvis/empty-000000")
        plan = self.plan(branch="jarvis/empty-000000")
        self.assertEqual(plan.refusal, pr.REFUSE_NO_COMMITS)
        self.assertFalse(plan.ok)

    def test_commits_of_the_local_base_that_were_never_pushed_are_listed_and_scanned(self) -> None:
        text = fake_secrets()["github_token"]
        (self.repo / "base.txt").write_text(f"{text}\n")
        sh(self.repo, "add", "-A")
        sh(self.repo, "commit", "-qm", "Only here, never pushed")      # on main, and the job's branch starts from it
        self.work()
        plan = self.plan()
        # The push sends everything GitHub lacks: both commits, so the card lists and scans both.
        self.assertEqual([subject for _, subject in plan.commits], ["Add dark mode", "Only here, never pushed"])
        self.assertEqual(plan.commit_count, 2)
        self.assertIn(("A", "base.txt"), plan.files)
        self.assertEqual([(hit.file, hit.line, hit.kind) for hit in plan.hits], [("base.txt", 1, "github_token")])
        self.assertFalse(plan.ok)
        self.assertFalse(pr.open_pr(plan, runner=self.no_gh, which=lambda name: None).ok)
        self.assertEqual(self.remote_refs(), [])
        # once GitHub has that commit it is no longer part of this push
        sh(self.repo, "push", "-q", "origin", "main")
        plan = self.plan()
        self.assertEqual((plan.commit_count, plan.hits), (1, []))

    def test_without_a_copy_of_the_base_from_github_nothing_is_offered(self) -> None:
        self.work()
        sh(self.repo, "update-ref", "-d", "refs/remotes/origin/main")
        plan = self.plan()
        self.assertEqual(plan.refusal, "Jarvis can't see main on GitHub from here, so it can't tell what a push would "
                                       "send. Fetch main first.")
        self.assertFalse(plan.ok)
        result = pr.open_pr(plan, runner=self.no_gh, which=lambda name: None)
        self.assertEqual((result.ok, result.reason), (False, plan.refusal))
        self.assertEqual(self.remote_refs(), [])

    def test_the_copy_of_the_base_moving_after_the_card_is_drawn_stops_the_push(self) -> None:
        self.work()
        plan = self.plan()
        self.assertTrue(plan.ok, plan.blocked)
        sh(self.repo, "update-ref", "refs/remotes/origin/main", sh(self.repo, "rev-parse", self.branch))   # a fetch happened
        result = pr.open_pr(plan, runner=self.no_gh, which=lambda name: None)
        self.assertEqual((result.ok, result.reason), (False, pr.REFUSE_BASE_MOVED))
        self.assertEqual(self.remote_refs(), [])

    def test_the_pieces_of_a_plan_show_no_file_url_or_reason_in_their_repr(self) -> None:
        hit = pr.SecretHit("secret-place/key.pem", 7, "private_key")
        done = pr.PrResult(False, url="https://github.com/example/demo/pull/9", kind="pr", reason="SECRETREASON")
        for text in (repr(hit), repr(done), repr([hit, done]), str(hit), str(done)):
            self.assertNotIn("secret-place", text)
            self.assertNotIn("key.pem", text)
            self.assertNotIn("github.com", text)
            self.assertNotIn("SECRETREASON", text)
        self.assertEqual(repr(hit), "SecretHit(line=7, kind='private_key')")
        self.assertEqual((done.url, done.reason), ("https://github.com/example/demo/pull/9", "SECRETREASON"))

    # ---- the secret scan --------------------------------------------------------------------------------------------

    def test_each_secret_kind_is_a_hit_with_file_and_line(self) -> None:
        secrets = fake_secrets()
        files = {f"src/{kind}.txt": f"fine line\n{text}\nlast\n" for kind, text in secrets.items()}
        self.work(files)
        with self.assertLogs("briefing_reader.coder.pr", "INFO") as logs:
            plan = self.plan()
        self.assertFalse(plan.ok)
        self.assertEqual({(hit.file, hit.line, hit.kind) for hit in plan.hits},
                         {(f"src/{kind}.txt", 2, kind) for kind in secrets})
        shown = " ".join([repr(plan), repr(plan.hits), plan.blocked, *[hit.words() for hit in plan.hits], *logs.output])
        for kind, text in secrets.items():
            value = text.split("= ", 1)[-1].strip('"')
            self.assertNotIn(value, shown, kind)
        self.assertIn("src/", plan.blocked)
        self.assertIn("line 2", plan.blocked)

    def test_secret_files_by_name(self) -> None:
        self.work({".env": "A=1\n", "keys/server.pem": "x\n", "notes.txt": "hi\n"})
        plan = self.plan()
        self.assertEqual({(hit.file, hit.line, hit.kind) for hit in plan.hits},
                         {(".env", 0, "secret_file"), ("keys/server.pem", 0, "secret_file")})
        self.assertFalse(plan.ok)

    def test_owner_email_is_a_hit_only_when_given(self) -> None:
        self.work({"notes.txt": f"fine\ncontact {OWNER_EMAIL.upper()} please\n"})
        plan = self.plan()
        self.assertEqual([(hit.file, hit.line, hit.kind) for hit in plan.hits], [("notes.txt", 2, "owner_email")])
        self.assertNotIn(OWNER_EMAIL, repr(plan) + plan.blocked + repr(plan.hits))
        self.assertTrue(self.plan(owner_emails=[]).ok)
        self.assertTrue(self.plan(owner_emails=["not an email"]).ok)

    def test_only_added_lines_are_scanned(self) -> None:
        text = fake_secrets()["aws_key"]
        sh(self.repo, "checkout", "-q", "main")
        (self.repo / "old.txt").write_text(f"{text}\nkeep\n")
        sh(self.repo, "add", "-A")
        sh(self.repo, "commit", "-qm", "old")
        sh(self.repo, "push", "-q", "origin", "main")           # (the old line is on GitHub already)
        self.work({"old.txt": f"{text}\nkeep\nnew line\n"})
        self.assertTrue(self.plan().ok)

    def test_a_secret_added_then_removed_inside_the_branch_still_blocks(self) -> None:
        text = fake_secrets()["github_token"]
        self.work({"conf.txt": f"first\n{text}\n"})
        (self.repo / "conf.txt").write_text("first\n")
        sh(self.repo, "add", "-A")
        sh(self.repo, "commit", "-qm", "Take it out again")
        plan = self.plan()
        self.assertEqual(plan.commit_count, 2)
        self.assertEqual([(hit.file, hit.line, hit.kind) for hit in plan.hits], [("conf.txt", 2, "github_token")])
        self.assertFalse(plan.ok)
        self.assertIn("conf.txt", plan.blocked)
        self.assertNotIn(text, repr(plan) + plan.blocked + repr(plan.hits))
        self.assertFalse(pr.open_pr(plan, runner=self.no_gh).ok)
        self.assertEqual(self.remote_refs(), [])

    def test_a_clean_history_of_two_commits_has_no_hit(self) -> None:
        self.work({"a.txt": "one\n"})
        (self.repo / "b.txt").write_text("two\n")
        sh(self.repo, "add", "-A")
        sh(self.repo, "commit", "-qm", "More")
        plan = self.plan()
        self.assertTrue(plan.ok, plan.blocked)
        self.assertEqual(plan.commit_count, 2)

    def test_a_secret_far_along_a_long_line_is_found(self) -> None:
        text = fake_secrets()["aws_key"]
        self.work({"min.js": "x" * 30000 + " " + text + "\n", "wide.txt": " " * 19990 + text + " tail\n",
                   "far.txt": " " * 90000 + text + "\n"})
        plan = self.plan()
        self.assertEqual({(hit.file, hit.line, hit.kind) for hit in plan.hits},
                         {("min.js", 1, "aws_key"), ("wide.txt", 1, "aws_key"), ("far.txt", 1, "aws_key")})
        self.assertFalse(plan.ok)
        # the chunks overlap, so a secret on the join of two is whole in one of them
        for pad in range(19900, 20000, 7):
            self.assertEqual(pr._line_kinds(" " * pad + text, ()), ["aws_key"], pad)
        # the owner's email is found anywhere in a long line too
        self.assertEqual(pr._line_kinds("y" * 50000 + OWNER_EMAIL, (OWNER_EMAIL,)), ["owner_email"])
        self.assertEqual(pr._line_kinds("y" * 50000, (OWNER_EMAIL,)), [])

    def test_a_line_too_long_to_check_blocks_with_plain_words(self) -> None:
        with mock.patch.object(pr, "_TOO_LONG", 60000):
            self.assertEqual(pr._line_kinds("a" * 60001, ()), ["too_long"])
            self.assertEqual(pr._line_kinds("a" * 60000, ()), [])
            self.work({"data/big.txt": "fine\n" + "a" * 60001 + "\n"})
            plan = self.plan()
        self.assertEqual([(hit.file, hit.line, hit.kind) for hit in plan.hits], [("data/big.txt", 2, "too_long")])
        self.assertFalse(plan.ok)
        self.assertEqual(plan.hits[0].words(), "A line in data/big.txt is too long to check")
        self.assertIn("A line in data/big.txt is too long to check", plan.blocked)
        self.assertNotIn("Possible secrets", plan.blocked)
        self.assertFalse(pr.open_pr(plan, runner=self.no_gh).ok)
        self.assertEqual(self.remote_refs(), [])

    def test_a_plus_plus_line_is_still_an_added_line(self) -> None:
        text = fake_secrets()["github_token"]
        self.work({"x.txt": f"a\n++ {text}\n"})
        self.assertEqual([(h.file, h.line) for h in self.plan().hits], [("x.txt", 2)])

    # ---- the push ---------------------------------------------------------------------------------------------------

    @staticmethod
    def no_gh(argv: list[str], cwd: Path, timeout: float, env: dict[str, str]) -> tuple[int, str]:
        raise AssertionError("gh must not run")

    def recording_gh(self, calls: list[list[str]], bodies: list[str], code: int = 0,
                     out: str = PR_URL + "\n"):
        def run(argv: list[str], cwd: Path, timeout: float, env: dict[str, str]) -> tuple[int, str]:
            calls.append(list(argv))
            bodies.append(Path(argv[argv.index("--body-file") + 1]).read_text(encoding="utf-8"))
            return code, out
        return run

    def pushes(self, calls: list[tuple[object, ...]]) -> list[tuple[object, ...]]:
        return [args for args in calls if "push" in args]

    def recorded_git(self, calls: list[tuple[object, ...]]):
        real = pr.run_git

        def wrapper(folder: Path, *args: str, **kwargs: object):
            calls.append(args)
            return real(folder, *args, **kwargs)  # type: ignore[arg-type]
        return mock.patch.object(pr, "run_git", wrapper)

    def test_real_push_to_the_bare_repo_then_gh_pr_create(self) -> None:
        self.work()
        plan = self.plan()
        git_calls: list[tuple[object, ...]] = []
        gh_calls: list[list[str]] = []
        bodies: list[str] = []
        fake_gh = os.path.join(tempfile.gettempdir(), "gh-fake", "gh.exe")
        with self.recorded_git(git_calls):
            result = pr.open_pr(plan, runner=self.recording_gh(gh_calls, bodies), which=lambda name: fake_gh)
        self.assertEqual((result.ok, result.kind, result.url, result.pushed), (True, "pr", PR_URL, True))
        self.assertEqual(self.remote_refs(), [f"refs/heads/{self.branch}"])
        self.assertEqual(sh(self.repo, "config", f"branch.{self.branch}.remote"), "origin")
        pushed = self.pushes(git_calls)
        self.assertEqual(pushed, [("push", "-u", "origin", f"refs/heads/{self.branch}:refs/heads/{self.branch}")])
        self.assertEqual(len(gh_calls), 1)
        argv = gh_calls[0]
        self.assertEqual(argv[0], fake_gh)
        self.assertEqual(argv[1:3], ["pr", "create"])
        self.assertEqual(argv[argv.index("--base") + 1], "main")
        self.assertEqual(argv[argv.index("--head") + 1], self.branch)
        self.assertEqual(argv[argv.index("--title") + 1], "Dark mode")
        self.assertEqual(argv[argv.index("--repo") + 1], "example/demo")
        self.assertEqual(bodies[0], plan.body)
        self.assertFalse(Path(argv[argv.index("--body-file") + 1]).exists())     # the temp file is gone

    def test_argv_never_holds_force(self) -> None:
        self.work()
        plan = self.plan()
        git_calls: list[tuple[object, ...]] = []
        gh_calls: list[list[str]] = []
        with self.recorded_git(git_calls):
            pr.open_pr(plan, runner=self.recording_gh(gh_calls, []), which=lambda name: os.path.abspath("gh.exe"))
        for args in [*git_calls, *gh_calls]:
            for arg in args:
                text = str(arg)
                self.assertNotIn("--force", text)
                self.assertNotIn("--mirror", text)
                self.assertNotEqual(text, "-f")
        for args in self.pushes(git_calls):
            self.assertFalse(any(str(a).startswith("+") or ":+" in str(a) for a in args))

    def test_no_gh_gives_the_compare_url_after_the_push(self) -> None:
        self.work()
        plan = self.plan()
        result = pr.open_pr(plan, runner=self.no_gh, which=lambda name: None)
        self.assertEqual((result.ok, result.kind, result.pushed), (True, "compare", True))
        self.assertEqual(result.url, f"https://github.com/example/demo/compare/main...{self.branch}")
        self.assertEqual(self.remote_refs(), [f"refs/heads/{self.branch}"])

    def test_a_gh_inside_the_project_is_not_used(self) -> None:
        self.work()
        plan = self.plan()
        inside = str(self.repo / "gh.exe")
        result = pr.open_pr(plan, runner=self.no_gh, which=lambda name: inside)
        self.assertEqual(result.kind, "compare")

    def test_gh_failure_keeps_the_push_and_offers_the_compare_page(self) -> None:
        self.work()
        plan = self.plan()
        calls: list[list[str]] = []
        result = pr.open_pr(plan, runner=self.recording_gh(calls, [], code=1, out=""),
                            which=lambda name: os.path.abspath("gh.exe"))
        self.assertEqual((result.ok, result.pushed, result.kind), (False, True, "compare"))
        self.assertIn("compare", result.url)
        self.assertTrue(result.reason)

    def test_push_failure_is_plain_words_without_the_url(self) -> None:
        self.work()
        plan = self.plan()
        rmtree_force(self.bare)                                  # (the pushed objects are read-only)
        result = pr.open_pr(plan, runner=self.no_gh, which=lambda name: None)
        self.assertEqual((result.ok, result.pushed, result.url), (False, False, ""))
        self.assertIn("Nothing", result.reason)
        self.assertNotIn(str(self.bare), result.reason)
        self.assertNotIn("github.com", result.reason)

    def test_hits_and_refusals_push_nothing(self) -> None:
        self.work({"x.txt": fake_secrets()["jwt"] + "\n"})
        plan = self.plan()
        self.assertTrue(plan.hits)
        git_calls: list[tuple[object, ...]] = []
        with self.recorded_git(git_calls):
            result = pr.open_pr(plan, runner=self.no_gh, which=lambda name: None)
        self.assertFalse(result.ok)
        self.assertEqual(self.pushes(git_calls), [])
        self.assertEqual(self.remote_refs(), [])

    def test_checked_again_right_before_the_push(self) -> None:
        self.work()
        # The branch moved since the card was drawn.
        plan = self.plan()
        (self.repo / "late.txt").write_text("late\n")
        sh(self.repo, "add", "-A")
        sh(self.repo, "commit", "-qm", "late")
        self.assertIn("changed", pr.open_pr(plan, runner=self.no_gh, which=lambda name: None).reason)
        # The branch became the default branch.
        plan = self.plan()
        sh(self.repo, "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/origin/{self.branch}")
        self.assertEqual(pr.open_pr(plan, runner=self.no_gh, which=lambda name: None).reason, pr.REFUSE_DEFAULT)
        sh(self.repo, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        # The remote changed.
        plan = self.plan()
        sh(self.repo, "remote", "set-url", "origin", "https://github.com/example/other.git")
        self.assertIn("remote", pr.open_pr(plan, runner=self.no_gh, which=lambda name: None).reason.casefold())
        # The edited title or body holds a secret or the owner's email.
        sh(self.repo, "remote", "set-url", "origin", GITHUB_URL)
        plan = self.plan()
        plan.title = f"Mail {OWNER_EMAIL}"
        reason = pr.open_pr(plan, runner=self.no_gh, which=lambda name: None).reason
        self.assertIn("title", reason)
        self.assertNotIn(OWNER_EMAIL, reason)
        plan = self.plan()
        plan.body += "\n" + fake_secrets()["slack_token"]
        self.assertIn("description", pr.open_pr(plan, runner=self.no_gh, which=lambda name: None).reason)
        self.assertEqual(self.remote_refs(), [])


if __name__ == "__main__":
    unittest.main()
