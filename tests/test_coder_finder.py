"""coder.finder (PLAN-coder part 5): which folder a coding request means - matched by name one level under the roots, a folder
Jarvis never works in never offered, the tags read for the best few. Every folder is a temp folder and every name invented."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from briefing_reader.coder import finder


def sh(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args], cwd=folder,
                   capture_output=True, check=True)


class ScoreTests(unittest.TestCase):
    def test_names_match_by_their_words_not_their_spelling(self) -> None:
        self.assertEqual(finder.score("planner-app", "planner app"), finder.EXACT)
        self.assertEqual(finder.score("Planner_App", "planner-app"), finder.EXACT)
        self.assertEqual(finder.score("plannerapp", "planner app"), finder.EXACT)
        self.assertEqual(finder.score("planner-app", "planner"), finder.ALL_WORDS)
        self.assertEqual(finder.score("my.planner.app", "App Planner"), finder.ALL_WORDS)
        self.assertEqual(finder.score("planner-app", "plan"), finder.PREFIX)
        self.assertEqual(finder.score("planner-app", "planner budget"), finder.SOME_WORDS)
        self.assertEqual(finder.score("planner-app", "budget"), 0)
        self.assertEqual(finder.score("planner-app", ""), 0)
        self.assertEqual(finder.score("", "planner"), 0)

    def test_the_words_of_a_name(self) -> None:
        self.assertEqual(finder.words_of("Planner_App-2 x"), ["planner", "app", "2", "x"])
        self.assertEqual(finder.words_of(None), [])


class OpenedTests(unittest.TestCase):
    NOW = datetime(2026, 12, 1, 15, 0, 0)

    def test_the_words(self) -> None:
        self.assertEqual(finder.opened_words((self.NOW - timedelta(hours=2)).timestamp(), self.NOW), "Opened today")
        self.assertEqual(finder.opened_words((self.NOW - timedelta(days=1)).timestamp(), self.NOW), "Opened yesterday")
        self.assertEqual(finder.opened_words(datetime(2026, 11, 22, 9, 0).timestamp(), self.NOW), "Opened Nov 22")
        self.assertEqual(finder.opened_words(datetime(2025, 3, 5, 9, 0).timestamp(), self.NOW), "Opened Mar 2025")
        self.assertEqual(finder.opened_words(0.0, self.NOW), "")


class FindTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(os.path.realpath(tempfile.mkdtemp(prefix="coder-find-")))
        self.root = self.base / "Projects"
        self.root.mkdir()
        self.other = self.base / "Work"
        self.other.mkdir()
        (self.base / "Local").mkdir()
        (self.base / "me").mkdir()
        self.env = {"LOCALAPPDATA": str(self.base / "Local"), "USERPROFILE": str(self.base / "me")}
        self.now = datetime.now()

    def tearDown(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)

    def make(self, name: str, *, root: Path | None = None, repo: bool = False, tests: bool = False,
             age_days: int = 0) -> Path:
        folder = (root or self.root) / name
        folder.mkdir()
        (folder / "main.py").write_text("x = 1\n")
        if tests:
            (folder / "test_main.py").write_text("import unittest\n")
        if repo:
            sh(folder, "init", "-q", "-b", "main")
            sh(folder, "add", "-A")
            sh(folder, "commit", "-qm", "start")
        if age_days:
            then = (self.now - timedelta(days=age_days)).timestamp()
            for item in (folder, folder / ".git/HEAD", folder / ".git/index", folder / ".git/FETCH_HEAD"):
                if item.exists():
                    os.utime(item, (then, then))
        return folder

    def find(self, wanted: str, **kwargs) -> finder.Search:
        return finder.find_projects([self.root, self.other], wanted, environ=self.env, **kwargs)

    def test_the_best_match_first_then_the_newest(self) -> None:
        self.make("planner-app", age_days=3)
        self.make("planner-notes", age_days=1)
        self.make("budget-tracker")
        self.make("planner", root=self.other, age_days=9)
        self.make("old-planner-app-copy", age_days=20)
        found = self.find("planner app", limit=10).found
        self.assertEqual([item.name for item in found], ["planner-app", "old-planner-app-copy", "planner-notes", "planner"])
        self.assertEqual(found[0].score, finder.EXACT)
        self.assertNotIn("budget-tracker", [item.name for item in found])

    def test_one_level_deep_and_no_hidden_or_file_entries(self) -> None:
        self.make("planner-app")
        (self.root / "planner-app" / "planner-inner").mkdir()
        (self.root / ".planner-hidden").mkdir()
        (self.root / "planner-file.txt").write_text("x")
        names = [item.name for item in self.find("planner").found]
        self.assertEqual(names, ["planner-app"])

    def test_no_name_lists_the_newest_folders(self) -> None:
        self.make("alpha", age_days=5)
        self.make("beta", age_days=1)
        self.make("gamma", age_days=9)
        search = self.find("", limit=2)
        self.assertEqual([item.name for item in search.found], ["beta", "alpha"])
        self.assertTrue(all(item.score == 0 for item in search.found))
        self.assertEqual(search.roots_read, 2)

    def test_the_limit_and_a_missing_root(self) -> None:
        for number in range(6):
            self.make(f"planner-{number}")
        search = finder.find_projects([self.root, self.base / "nowhere", ""], "planner", environ=self.env)
        self.assertEqual(len(search.found), finder.LIMIT)
        self.assertEqual(search.roots_read, 1)

    def test_a_folder_jarvis_never_works_in_is_never_offered(self) -> None:
        app = self.make("planner-installed")
        data = self.make("planner-data")
        self.make("planner-app")
        names = [item.name for item in self.find("planner", jarvis_dirs=[app, data]).found]
        self.assertEqual(names, ["planner-app"])
        # a folder that holds one of Jarvis's own folders is too big to work in
        self.make("holder")
        inner = self.root / "holder" / "inside"
        inner.mkdir()
        self.assertEqual([item.name for item in self.find("holder", jarvis_dirs=[inner]).found], [])
        # a place Windows keeps for programs' own data
        (self.base / "Local" / "planner-x").mkdir()
        self.assertEqual([item.name for item in finder.find_projects([self.base / "Local"], "planner",
                                                                       environ=self.env).found], [])

    def test_the_tags_say_git_and_tests_and_when(self) -> None:
        self.make("planner-app", repo=True, tests=True, age_days=2)
        self.make("planner-notes")
        rows = finder.candidates(self.find("planner"), self.now)
        by_name = {found.name: (found, row) for found, row in rows}
        found, row = by_name["planner-app"]
        self.assertEqual((found.git, found.tests), (True, True))
        words = [words for words, _tone in row.tags]
        self.assertEqual(words[0], finder.opened_words(found.modified, self.now))
        self.assertIn("Git · undo works", words)
        self.assertIn("Has tests", words)
        found, row = by_name["planner-notes"]
        self.assertEqual((found.git, found.tests), (False, False))
        self.assertIn(("No git · undo not possible", "warn"), row.tags)
        self.assertNotIn("Has tests", [words for words, _tone in row.tags])
        self.assertRegex(row.key, r"^p[0-9a-f]{10}$")

    def test_a_folder_inside_a_repo_has_no_undo(self) -> None:
        outer = self.make("planner-outer", repo=True)
        (outer / "sub").mkdir()
        inner = Path(os.path.realpath(outer / "sub"))
        read = finder.read_tags(finder.Found(path=inner, name="sub"))
        self.assertFalse(read.git)

    def test_the_best_one_is_marked_only_when_it_is_clear(self) -> None:
        self.make("planner-app")
        self.make("planner-notes")
        rows = finder.candidates(self.find("planner app"), self.now)
        self.assertEqual([(found.name, row.best) for found, row in rows], [("planner-app", True), ("planner-notes", False)])
        rows = finder.candidates(self.find("planner"), self.now)       # two folders with the same score: none is the best
        self.assertEqual([row.best for _found, row in rows], [False, False])
        rows = finder.candidates(self.find(""), self.now)
        self.assertEqual([row.best for _found, row in rows], [False, False])

    def test_keys_are_stable_and_ids_the_page_accepts(self) -> None:
        folder = self.make("planner-app")
        first = finder.Found(path=folder, name=folder.name).key
        again = finder.Found(path=Path(str(folder)), name="x").key
        self.assertEqual(first, again)
        self.assertRegex(first, r"^p[0-9a-f]{10}$")

    def test_nothing_of_the_search_reaches_the_log_or_the_repr(self) -> None:
        self.make("planner-app")
        with self.assertLogs("briefing_reader.coder.finder", "INFO") as logs:
            search = self.find("planner")
        shown = " ".join([*logs.output, repr(search), repr(search.found[0])])
        self.assertNotIn("planner", shown)
        self.assertNotIn(str(self.base), shown)


if __name__ == "__main__":
    unittest.main()
