"""Files the owner names in an Ask by their full path, read on this PC for the planner's <files> block (no Qt at import).

    named_paths(command)            the full Windows paths in the owner's words ("C:\\notes\\plan.md", or quoted when
                                    they hold spaces), at most MAX_FILES, in the order said
    named_folders(command)          the known folders named ("... in Downloads", "on my Desktop", "in Documents")
    titled_match(command, names)    the one file name of a folder's listing whose title the owner said (or None)
    FileReader(backend_factory, excluded=, data_dir=)
        read(command)               -> tuple[NamedFile, ...]: each named path read, or refused with a plain reason
    files_block(files, redact=)     the <files> block's text (empty when no file was named)

A named path is read only when all of these hold, the desktop feature's own checks (desktop.paths.check_path) with
the path's drive as the one root, since the owner chose this file by typing its path, as with a dropped file:
- the name is not secret-shaped (desktop.guard.sensitive_file_name: .env, tokens, client secrets, credentials,
  accounts, passwords, keys ...);
- the type is text, Markdown, CSV or PDF (READ_EXTENSIONS), and it is a file of at most MAX_FILE_BYTES;
- the path is plain and local (no network or removable drive, no device or stream form), with no link or junction
  anywhere in it, and not in a place Jarvis never touches: Windows, Program Files, ProgramData, AppData (local and
  roaming, so Jarvis's own data folder and every sign-in file in it), the Jarvis project and its data folder, a
  folder named like a secret store (.ssh, .gnupg, .aws), and any folder holding a code marker (.git, .env, venv,
  node_modules ...).

What is read is text only: a PDF's text layer (capture_files.read_pdf; its pictures are not sent), a text file as
UTF-8 (else Windows-1252). Anything that plainly is a key or a password is taken out (guard.scrub_secrets). At most
MAX_FILE_CHARS characters of one file and MAX_FILES_CHARS of all go to Claude; the rest is counted as left out.

A file named by its title and a known folder ("my Review for final-list of topics file in Downloads", bug hunt
L-B10) is looked up in that folder only (its own listing, never its subfolders): the one file whose name without its
ending is said in the Ask, as whole words; the longest such title wins, and two files with that same title (a .pdf
and a .txt) are taken only when one of them is a type Jarvis reads. Nothing found: nothing is read, as before (the
planner then asks for the full path). The path found is then read with every check above.

Nothing here is logged but counts and reason words: never a path, a name or a file's text.
"""

from __future__ import annotations

import logging
import ntpath
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from ..desktop import guard, paths

logger = logging.getLogger(__name__)

MAX_FILES = 2                   # paths read from one Ask
MAX_FILE_BYTES = 2_000_000      # a file larger than this is refused unread
MAX_FILE_CHARS = 20_000         # one file's text given to Claude
MAX_FILES_CHARS = 24_000        # the whole <files> block's text
MAX_LINE_CHARS = 1_000          # one line of a file
MAX_BLOCK_CHARS = 30_000        # the <files> block, headers and indents included (context.MAX_FILES_BLOCK_CHARS)
TEXT_EXTENSIONS = (".txt", ".md", ".markdown", ".csv")
PDF_EXTENSION = ".pdf"
READ_EXTENSIONS = TEXT_EXTENSIONS + (PDF_EXTENSION,)

# Why a named file was not read: a word (logged) and what Jarvis says (given to the planner, which says it).
SECRET, KIND, PLACE, MISSING, NOT_A_FILE, TOO_LARGE, UNREADABLE, EMPTY, PASSWORD, OFF = (
    "secret", "kind", "place", "missing", "not_a_file", "too_large", "unreadable", "empty", "password", "off")
REASON_WORDS = {
    SECRET: "Jarvis never reads files named like passwords, keys, tokens or sign-ins",
    KIND: "Jarvis reads text, Markdown, CSV and PDF files only",
    PLACE: "that file is in a place Jarvis never reads (system folders, AppData, code folders, Jarvis's own "
           "folders, linked folders or network drives)",
    MISSING: "there is no file at that path",
    NOT_A_FILE: "that path is a folder, not a file",
    TOO_LARGE: "the file is over 2 MB",
    UNREADABLE: "Jarvis couldn't read that file",
    EMPTY: "there is no text in that file",
    PASSWORD: "that PDF has a password, so Jarvis didn't read it",
    OFF: "reading files is not available just now",
}

# A full path: a drive letter, a colon and a backslash, then anything but whitespace and the characters a path never
# holds; or the same inside double quotes, spaces allowed. Trailing sentence punctuation is not part of it.
_QUOTED_RE = re.compile(r'"([A-Za-z]:\\[^"<>|?*\r\n]+)"')
_BARE_RE = re.compile(r'(?<![\w\\/])([A-Za-z]:\\[^\s"<>|?*]+)')
# Unquoted, spaces allowed: up to the first file extension that ends a word ("C:\My Notes\week plan.md please").
_SPACED_RE = re.compile(r'(?<![\w\\/])([A-Za-z]:\\[^"<>|?*\r\n]{0,240}?\.[A-Za-z0-9]{1,8})'
                        r'(?=$|[\s,;:!?)\]}\'"]|\.(?:\s|$))')
_TRAILING = ".,;:!?)]}'"


@dataclass(frozen=True)
class NamedFile:
    name: str = ""           # the file's own name (what the owner sees), never the folders
    text: str = ""           # what goes to Claude ("" when refused)
    left_out: int = 0        # characters not given (over the caps)
    problem: str = ""        # "" read, else a reason word
    scrubbed: int = 0        # keys or passwords taken out

    @property
    def ok(self) -> bool:
        return not self.problem

    def __repr__(self) -> str:                       # the name and the text are the owner's; never in a log
        return f"NamedFile(chars={len(self.text)}, left_out={self.left_out}, problem={self.problem!r})"


# "in Downloads", "on my Desktop", "from the Documents folder": the known folders an Ask may name a file in.
TITLED_FOLDERS = {"downloads": "downloads", "download": "downloads", "desktop": "desktop", "documents": "documents"}
_FOLDER_RE = re.compile(r"\b(?:in|on|from|inside|under)\s+(?:my\s+|the\s+)?(downloads?|desktop|documents)\b",
                        re.IGNORECASE)
MIN_TITLE_CHARS = 4             # a shorter file title ("a.txt") is never matched from the owner's words


def named_folders(command: Any) -> list[str]:
    """The known folders (TITLED_FOLDERS keys of desktop.backend.KNOWN_FOLDERS) the Ask names, each once, in order."""
    if not isinstance(command, str):
        return []
    found: list[str] = []
    for match in _FOLDER_RE.finditer(command):
        name = TITLED_FOLDERS[match.group(1).casefold()]
        if name not in found:
            found.append(name)
    return found


def _plain(text: str) -> str:
    text = text.casefold().replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return " ".join(re.sub(r"[_]+", " ", text).split())


def titled_match(command: Any, names: Sequence[str]) -> str | None:
    """The one name in ``names`` (a folder's files) whose title (the name without its ending) the owner said, as
    whole words; the longest title said wins. None when none is said or the longest is not one file (see the module
    docstring for a .pdf and a .txt of one title)."""
    if not isinstance(command, str):
        return None
    said = _plain(command)
    hits: list[tuple[int, str]] = []
    for name in names:
        stem, ext = ntpath.splitext(str(name))
        title = _plain(stem if ext else str(name))
        if len(title) < MIN_TITLE_CHARS or not re.search(r"[^\W\d_]", title):
            continue
        if re.search(rf"(?<![\w]){re.escape(title)}(?![\w])", said) or (
                ext and re.search(rf"(?<![\w]){re.escape(_plain(str(name)))}(?![\w])", said)):
            hits.append((len(title), str(name)))
    if not hits:
        return None
    longest = max(length for length, _ in hits)
    best = [name for length, name in hits if length == longest]
    if len(best) > 1:
        best = [name for name in best if ntpath.splitext(name)[1].casefold() in READ_EXTENSIONS]
    return best[0] if len(best) == 1 else None


def named_paths(command: Any) -> list[str]:
    """The full Windows paths in ``command``, quoted ones first in place, each once, at most MAX_FILES."""
    if not isinstance(command, str):
        return []
    found: list[tuple[int, str]] = []
    taken: list[tuple[int, int]] = []
    for match in _QUOTED_RE.finditer(command):
        found.append((match.start(), match.group(1).rstrip()))
        taken.append(match.span())
    for pattern in (_SPACED_RE, _BARE_RE):
        for match in pattern.finditer(command):
            if any(start <= match.start() < end for start, end in taken):
                continue
            found.append((match.start(), match.group(1).rstrip(_TRAILING)))
            taken.append(match.span())
    result: list[str] = []
    for _, path in sorted(found):
        if path and ntpath.normcase(path) not in {ntpath.normcase(seen) for seen in result}:
            result.append(path)
    return result[:MAX_FILES]


class FileReader:
    """Reads the files an Ask names (see the module docstring). ``backend_factory`` makes the desktop backend
    (desktop.backend.Win32Backend in the app, a fake in the tests); ``excluded`` are the Jarvis project and its data
    folder; ``pdf_reader(path) -> (pages, pictures, count, problem)`` reads a PDF (capture_files.read_pdf);
    ``open_bytes(path, limit)`` reads at most ``limit`` bytes of a checked final path (the disk's; the tests' fake disk
    maps its pretend paths)."""

    def __init__(self, backend_factory: Callable[[], Any], *, excluded: Sequence[str] = (),
                 pdf_reader: Callable[[str], tuple[Any, Any, int, str]] | None = None,
                 open_bytes: Callable[[str, int], bytes] | None = None) -> None:
        self._backend_factory = backend_factory
        self._excluded = tuple(str(path) for path in excluded if path)
        self._pdf_reader = pdf_reader
        self._open_bytes = open_bytes or _open_bytes
        self._backend: Any = None
        self._base: paths.Scope | None = None

    def read(self, command: str) -> tuple[NamedFile, ...]:
        named = named_paths(command)
        if len(named) < MAX_FILES:
            for path in self._titled_paths(command):
                if len(named) < MAX_FILES and ntpath.normcase(path) not in {ntpath.normcase(seen) for seen in named}:
                    named.append(path)
        if not named:
            return ()
        files: list[NamedFile] = []
        budget = MAX_FILES_CHARS
        for path in named:
            try:
                item = self._read_one(path, budget)
            except Exception:  # noqa: BLE001 - a failed read is a refusal, never a failed Ask
                logger.warning("Ask: a named file could not be read (unexpected error)", exc_info=True)
                item = NamedFile(name=_name(path), problem=UNREADABLE)
            budget -= len(item.text)
            files.append(item)
        logger.info("Ask: %d file(s) named, %d read, refused: %s", len(files), sum(item.ok for item in files),
                    ", ".join(item.problem for item in files if item.problem) or "none")
        return tuple(files)

    def _titled_paths(self, command: str) -> list[str]:
        """The files named by title in a named known folder (see the module docstring); [] when none."""
        folders = named_folders(command)
        if not folders:
            return []
        found: list[str] = []
        try:
            backend = self._ensure_backend()
            for folder in folders:
                base = backend.known_folder(folder)
                if not base:
                    continue
                names = [entry.name for entry in backend.list_folder(base) if not entry.is_dir]
                name = titled_match(command, names)
                if name:
                    found.append(base.rstrip("\\") + "\\" + name)
        except Exception:  # noqa: BLE001 - a folder that can't be listed: nothing found, as before
            logger.info("Ask: a named folder could not be listed")
            return found
        logger.info("Ask: %d known folder(s) named, %d file(s) found by title", len(folders), len(found))
        return found

    # ---- one file ---------------------------------------------------------------------------------

    def _read_one(self, path: str, budget: int) -> NamedFile:
        name = _name(path)
        if guard.sensitive_file_name(name):
            return NamedFile(name=name, problem=SECRET)
        ext = ntpath.splitext(name)[1].casefold()
        if ext not in READ_EXTENSIONS:
            return NamedFile(name=name, problem=KIND)
        if paths.lexical_problem(path):
            return NamedFile(name=name, problem=PLACE)
        backend = self._ensure_backend()
        verdict = paths.check_path(path, self._scope_for(path, backend), backend)
        if not verdict.ok:
            return NamedFile(name=name, problem=MISSING if verdict.reason == paths.R_MISSING else PLACE)
        final = verdict.path
        if guard.sensitive_file_name(ntpath.basename(final)):          # a short name that was another long one
            return NamedFile(name=name, problem=SECRET)
        if ntpath.splitext(final)[1].casefold() not in READ_EXTENSIONS:
            return NamedFile(name=name, problem=KIND)
        info = backend.file_info(final)
        if info.is_dir:
            return NamedFile(name=name, problem=NOT_A_FILE)
        try:
            content = self._open_bytes(final, MAX_FILE_BYTES + 1)
        except OSError:
            return NamedFile(name=name, problem=UNREADABLE)
        if len(content) > MAX_FILE_BYTES:
            return NamedFile(name=name, problem=TOO_LARGE)
        if ext == PDF_EXTENSION:
            text, problem = self._pdf_text(final)
        else:
            text, problem = _text_of(content)
        if problem:
            return NamedFile(name=name, problem=problem)
        text, scrubbed = guard.scrub_secrets(text)
        text = text.strip()
        if not text:
            return NamedFile(name=name, problem=EMPTY)
        cap = max(0, min(MAX_FILE_CHARS, budget))
        return NamedFile(name=name, text=text[:cap], left_out=max(0, len(text) - cap), scrubbed=scrubbed)

    def _ensure_backend(self) -> Any:
        if self._backend is None:
            self._backend = self._backend_factory()
        return self._backend

    def _scope_for(self, path: str, backend: Any) -> paths.Scope:
        """The path's drive as the one root, with the desktop feature's excluded places (made once)."""
        if self._base is None:
            self._base = paths.load_scope((), (), backend, excluded=self._excluded)
        drive = path.replace("/", "\\")[:3].upper()
        return paths.Scope((paths.Root("drive", drive[:2], drive),), self._base.places, self._base.onedrive)

    def _pdf_text(self, path: str) -> tuple[str, str]:
        reader = self._pdf_reader
        if reader is None:
            from ..capture_files import read_pdf as reader          # Qt's PDF module: only when a PDF is named
        pages, _pictures, _count, problem = reader(path)
        if problem:
            return "", PASSWORD if problem == "password" else UNREADABLE
        text = "\n\n".join(getattr(page, "text", "") for page in pages)
        return text, "" if text.strip() else EMPTY


def _name(path: str) -> str:
    return ntpath.basename(path.replace("/", "\\").rstrip("\\")) or path


def _open_bytes(path: str, limit: int) -> bytes:
    with open(path, "rb") as handle:
        return handle.read(limit)


def _text_of(content: bytes) -> tuple[str, str]:
    if b"\x00" in content[:4096]:                                   # a binary file with a text name
        return "", UNREADABLE
    try:
        return content.decode("utf-8-sig"), ""
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace"), ""


def files_block(files: Sequence[NamedFile], *, redact: bool = False) -> str:
    """The <files> block (without its tags): one entry per named file. A read file's lines are indented by two spaces
    (each sanitized like any data field and at most MAX_LINE_CHARS); a refused one says why. ``redact`` (the dry
    run) gives each file's length instead of its text."""
    from .context import data

    entries: list[str] = []
    for item in files:
        name = data(item.name, 120) or "file"
        if item.problem:
            entries.append(f"file: {name} / NOT READ: {REASON_WORDS.get(item.problem, REASON_WORDS[UNREADABLE])}")
            continue
        head = f"file: {name} / read on this PC, {len(item.text)} characters"
        if item.left_out:
            head += f" (the last {item.left_out} characters left out)"
        if item.scrubbed:
            head += f" ({item.scrubbed} key(s) or password(s) taken out)"
        if redact:
            entries.append(f"{head}\n  [{len(item.text)} characters]")
            continue
        lines = [f"  {data(line, MAX_LINE_CHARS)}" for line in item.text.split("\n")]
        entries.append(head + "\n" + "\n".join(lines))
    text = "\n".join(entries)
    if len(text) > MAX_BLOCK_CHARS:                              # many short lines: their indents add up
        kept = text[:MAX_BLOCK_CHARS - 60].rsplit("\n", 1)[0]
        text = kept + f"\n  [{text.count(chr(10)) - kept.count(chr(10))} more line(s) left out]"
    return text


def default_reader(config: Any, project_root: Any = None) -> FileReader:
    """The app's reader (the window's Ask and ``--ask-text``): the real Windows backend, made at the
    first named path and never before; never the Jarvis project or its data folder; PDF text through
    capture_files (imported only when a PDF is read)."""
    from ..config import PROJECT_ROOT
    from ..desktop.backend import Win32Backend

    def read_pdf(path: str) -> Any:
        from ..capture_files import read_pdf as capture_read_pdf

        return capture_read_pdf(path)

    roots = (project_root if project_root is not None else PROJECT_ROOT, getattr(config, "project_root", None),
             getattr(config, "data_dir", None))
    return FileReader(Win32Backend, excluded=[str(path) for path in roots if path], pdf_reader=read_pdf)
