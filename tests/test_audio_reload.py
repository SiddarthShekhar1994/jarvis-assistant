"""Sounds after an audio device change, and the microphone list's never-used entries (the walkthrough of 2026-11-28,
fixes 6 and 7).

6. Jarvis started while a Remote Desktop session was disconnected (no audio device) and every soft sound failed to load
   ("QSoundEffect: playback of this format is not supported on the selected audio device", 13 times) and stayed broken
   after the reconnect. Now the sounds load again when the outputs change, and when a play finds the player broken (at
   most every RELOAD_AFTER_S). Fake players only: no test touches an audio device.
7. "Calls: 6 microphone entries could not be read" at every check: apps allowed the microphone that never used it have
   neither time in Windows' list. They are now simply not in use, with no warning.
"""

from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path

from briefing_reader import calls, sounds
from briefing_reader.sounds import DONE, RELOAD_AFTER_S, SoundBoard

STORE = "Contoso.Meet_8wekyb3d8bbwe"
OTHER = r"C:\Program Files\Callapp\callapp.exe"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Player:
    def __init__(self, ok: bool = True, broken: bool = False) -> None:
        self.ok, self.is_broken = ok, broken
        self.played: list[str] = []
        self.closed = False

    def play(self, name: str) -> bool:
        if self.ok:
            self.played.append(name)
        return self.ok

    def broken(self) -> bool:
        return self.is_broken

    def close(self) -> None:
        self.closed = True


class ReloadTests(unittest.TestCase):
    def make(self, *players: Player) -> tuple[SoundBoard, list[Player], list[dict], FakeClock]:
        made: list[Player] = []
        seen: list[dict] = []
        queue = list(players)
        clock = FakeClock()

        def factory(paths, _owner):
            seen.append(dict(paths))
            player = queue.pop(0) if queue else Player()
            made.append(player)
            return player

        board = SoundBoard(Path("unused"), clock=clock, test_guard=False, player_factory=factory)
        return board, made, seen, clock

    def test_reload_makes_the_players_again_from_the_same_files(self) -> None:
        board, made, seen, _clock = self.make(Player(), Player())
        board.use_files({"done": Path("a.wav")})
        with self.assertLogs("briefing_reader.sounds", logging.INFO) as logs:
            self.assertTrue(board.reload("device"))
        self.assertEqual(len(made), 2)
        self.assertTrue(made[0].closed)
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(board.reloads, 1)
        self.assertIn("Sounds: loaded again for the audio device (device)", "\n".join(logs.output))
        self.assertEqual(board.play(DONE), "")
        self.assertEqual(made[1].played, [DONE])

    def test_no_reload_before_the_files_or_under_the_test_guard(self) -> None:
        board, made, _seen, _clock = self.make()
        self.assertFalse(board.reload("device"))
        self.assertEqual(made, [])
        guarded = SoundBoard(Path("unused"), test_guard=True, player_factory=lambda _p, _o: Player())
        guarded.use_files({})
        self.assertFalse(guarded.reload("device"))
        self.assertEqual(guarded.reloads, 0)

    def test_a_broken_player_is_loaded_again_on_a_failed_play(self) -> None:
        board, made, _seen, clock = self.make(Player(ok=False, broken=True), Player(ok=False, broken=True), Player())
        board.use_files({})
        self.assertEqual(board.play(DONE), sounds.R_LOADING)       # this one is lost
        self.assertEqual((len(made), board.reloads), (2, 1))
        clock.now += 1.0
        self.assertEqual(board.play(DONE), sounds.R_LOADING)       # still broken: not again so soon
        self.assertEqual(len(made), 2)
        clock.now += RELOAD_AFTER_S
        self.assertEqual(board.play(DONE), sounds.R_LOADING)
        self.assertEqual(len(made), 3)
        clock.now += 1.0
        self.assertEqual(board.play(DONE), "")                     # the next one plays
        self.assertEqual(made[2].played, [DONE])

    def test_a_player_that_is_not_broken_is_kept(self) -> None:
        board, made, _seen, _clock = self.make(Player(ok=False, broken=False))
        board.use_files({})
        self.assertEqual(board.play(DONE), sounds.R_LOADING)
        self.assertEqual((len(made), board.reloads), (1, 0))

    def test_a_player_without_broken_is_kept(self) -> None:
        class Plain:
            def play(self, _name: str) -> bool:
                return False

        made: list[object] = []
        board = SoundBoard(Path("unused"), test_guard=False,
                           player_factory=lambda _p, _o: (made.append(Plain()), made[-1])[1])
        board.use_files({})
        self.assertEqual(board.play(DONE), sounds.R_LOADING)
        self.assertEqual(len(made), 1)

    def test_devices_are_never_watched_while_the_tests_run(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        board = SoundBoard(Path(tmp.name) / sounds.FOLDER, test_guard=False, player_factory=lambda _p, _o: Player())
        board._watch_devices()
        self.assertIsNone(board._devices)


class FakeReader:
    def __init__(self, packaged: dict | None = None, non_packaged: dict | None = None) -> None:
        self.packaged = packaged or {}
        self.non_packaged = {path.replace("\\", "#"): values for path, values in (non_packaged or {}).items()}

    def subkeys(self, path: str) -> list[str]:
        if path == "":
            return list(self.packaged) + ([calls.NON_PACKAGED] if self.non_packaged else [])
        if path == calls.NON_PACKAGED:
            return list(self.non_packaged)
        raise OSError("no such key")

    def values(self, path: str) -> dict:
        if path.startswith(calls.NON_PACKAGED + "\\"):
            return dict(self.non_packaged[path.split("\\", 1)[1]])
        return dict(self.packaged[path])


class NeverUsedTests(unittest.TestCase):
    def test_an_app_allowed_but_never_using_the_microphone_is_no_problem(self) -> None:
        never = {"Value": "Allow"}
        reader = FakeReader({STORE: never, "Other.App_1": {"Value": "Deny", "LastSetTime": 5}},
                            non_packaged={OTHER: never})
        found = calls.scan(reader)
        self.assertEqual(found, calls.Scan(False, 0))
        with self.assertNoLogs("briefing_reader.calls", logging.WARNING):
            self.assertFalse(calls.mic_in_use_by_others(reader, frozenset()))

    def test_a_never_used_entry_does_not_hide_one_in_use(self) -> None:
        reader = FakeReader({STORE: {"Value": "Allow"}},
                            non_packaged={OTHER: {calls.START: 133_000_000_000_000_000, calls.STOP: 0}})
        self.assertEqual(calls.scan(reader), calls.Scan(True, 0))

    def test_a_stop_time_alone_is_still_unreadable(self) -> None:
        self.assertEqual(calls.scan(FakeReader({STORE: {calls.STOP: 0}})), calls.Scan(False, 1))


if __name__ == "__main__":
    unittest.main()
