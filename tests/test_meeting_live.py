"""The live meeting helper, part 1: the recorder's tap, no-WAV mode, the piece cutter, the live speech worker
(fake speech, never a model), the echo drop and the live transcript. No real device, model or network."""

from __future__ import annotations

import json
import logging
import queue
import struct
import tempfile
import threading
import unittest
from pathlib import Path

from briefing_reader import meeting_live as ml
from briefing_reader import meetings as mt
from briefing_reader.meeting_audio import Recorder
from briefing_reader.talk_speech import Heard, SpeechClient
from tests.meeting_fakes import Clock, FakeBackend, tone

MARKER = "zanzibarquokka"


def peak_of(pcm: bytes) -> int:
    from briefing_reader.meeting_audio import peak

    return peak(pcm)


class ScriptedSpeech:
    """Words by loudness: a piece whose loudest sample is ``level`` is heard as ``words[level]``."""

    def __init__(self, words: dict[int, str] | None = None, *, peek_text: str = "partial words",
                 error: str = "") -> None:
        self.words = words or {}
        self.peek_text = peek_text
        self.error = error
        self.heard: list[int] = []
        self.peeks: list[int] = []
        self.closed = False

    def understand(self, pcm: bytes) -> Heard:
        level = peak_of(pcm)
        self.heard.append(level)
        if self.error:
            return Heard(False, error=self.error)
        return Heard(True, self.words.get(level, ""), ms=150)

    def peek(self, pcm: bytes) -> str | None:
        self.peeks.append(len(pcm))
        return self.peek_text

    def close(self) -> None:
        self.closed = True


def quiet(seconds: float) -> bytes:
    return tone(seconds, 0)


class PieceCutterTests(unittest.TestCase):
    def test_a_piece_closes_at_six_tenths_of_a_second_of_quiet(self) -> None:
        cutter = ml.PieceCutter(mt.MIC)
        self.assertEqual(cutter.feed(tone(1.0)), [])
        self.assertEqual(cutter.feed(quiet(0.5)), [])
        pieces = cutter.feed(quiet(0.1))
        self.assertEqual(len(pieces), 1)
        piece = pieces[0]
        self.assertEqual((piece.channel, piece.start, piece.end, piece.cut), (mt.MIC, 0.0, 1.0, "quiet"))
        self.assertAlmostEqual(piece.seconds, 1.6, places=2)
        self.assertIsNone(cutter.open_start)

    def test_quiet_before_a_piece_is_kept_only_as_a_short_lead_in(self) -> None:
        cutter = ml.PieceCutter(mt.MIC)
        cutter.feed(quiet(2.0))
        pieces = cutter.feed(tone(1.0) + quiet(0.6))
        self.assertEqual((pieces[0].start, pieces[0].end), (1.8, 3.0))

    def test_a_long_stretch_is_cut_at_twelve_seconds_and_goes_on(self) -> None:
        cutter = ml.PieceCutter(mt.MIC)
        pieces = cutter.feed(tone(15.0))
        self.assertEqual(len(pieces), 1)
        self.assertEqual((pieces[0].start, pieces[0].end, pieces[0].cut), (0.0, 12.0, "cap"))
        self.assertAlmostEqual(pieces[0].seconds, 12.0, places=2)
        self.assertEqual(cutter.open_start, 12.0)
        rest = cutter.flush()
        self.assertEqual((rest.start, rest.end, rest.cut), (12.0, 15.0, "end"))

    def test_a_click_is_dropped(self) -> None:
        cutter = ml.PieceCutter(mt.MIC)
        self.assertEqual(cutter.feed(tone(0.1) + quiet(1.0)), [])
        self.assertIsNone(cutter.flush())

    def test_odd_sized_bursts_are_cut_the_same(self) -> None:
        whole = ml.PieceCutter(mt.MIC).feed(tone(1.0) + quiet(0.7) + tone(2.0) + quiet(0.7))
        cutter = ml.PieceCutter(mt.MIC)
        data = tone(1.0) + quiet(0.7) + tone(2.0) + quiet(0.7)
        split: list = []
        for offset in range(0, len(data), 1234):
            split += cutter.feed(data[offset:offset + 1234])
        self.assertEqual([(p.start, p.end) for p in split], [(p.start, p.end) for p in whole])
        self.assertEqual([(p.start, p.end) for p in whole], [(0.0, 1.0), (1.6, 3.7)])

    def test_open_pcm_is_the_open_piece_so_far(self) -> None:
        cutter = ml.PieceCutter(mt.MIC)
        self.assertEqual(cutter.open_pcm(), b"")
        cutter.feed(tone(0.5))
        self.assertEqual(len(cutter.open_pcm()), len(tone(0.5)))
        self.assertAlmostEqual(cutter.position, 0.5)


class RecorderTapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = Clock()
        self.store = mt.MeetingStore(Path(self.tmp.name), now=self.clock.wall)
        self.backend = FakeBackend()

    def recorder(self, **kwargs) -> tuple[Recorder, mt.MeetingRecord]:
        request = mt.StartRequest(mt.MeetingInfo(), consent=True, consent_at=self.clock.wall())
        record = self.store.create(request)
        recorder = Recorder(self.backend, self.store, record, clock=self.clock.mono, wall=self.clock.wall, **kwargs)
        recorder.start()
        return recorder, record

    def run_for(self, recorder: Recorder, seconds: float, *, mic: bytes = b"", loop: bytes = b"") -> None:
        if mic:
            self.backend.live(mt.MIC).feed(mic)
        if loop:
            self.backend.live(mt.LOOPBACK).feed(loop)
        steps = int(round(seconds / 0.1))
        for _ in range(steps):
            self.clock.advance(0.1)
            recorder.tick()

    def test_the_tap_gets_what_each_file_gets(self) -> None:
        got: dict[str, bytearray] = {mt.MIC: bytearray(), mt.LOOPBACK: bytearray()}
        recorder, record = self.recorder(tap=lambda channel, data: got[channel].extend(data))
        self.run_for(recorder, 3.0, mic=tone(1.0))
        recorder.stop()
        folder = self.store.folder(record.id)
        for channel in mt.CHANNELS:
            wav = (folder / mt.AUDIO_FILES[channel]).read_bytes()[44:]
            self.assertEqual(bytes(got[channel]), wav, channel)
        self.assertTrue(got[mt.LOOPBACK], "the silent call audio is filled in for the tap too")
        self.assertEqual(peak_of(bytes(got[mt.LOOPBACK])), 0)

    def test_no_wav_is_written_unless_the_audio_is_kept(self) -> None:
        got: dict[str, int] = {mt.MIC: 0, mt.LOOPBACK: 0}

        def tap(channel: str, data: bytes) -> None:
            got[channel] += len(data)

        recorder, record = self.recorder(tap=tap, keep_audio=False)
        self.run_for(recorder, 3.0, mic=tone(1.0), loop=tone(2.0))
        self.assertTrue(recorder.stop())
        folder = self.store.folder(record.id)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), [mt.RECORD_FILE])
        self.assertGreaterEqual(got[mt.MIC], len(tone(1.5)), "1 s of sound, then silence filled in")
        self.assertEqual(got[mt.LOOPBACK], len(tone(2.0)))
        loaded = self.store.load(record.id)
        self.assertEqual(loaded.status, mt.STATUS_RECORDED)
        self.assertAlmostEqual(loaded.duration_s, 3.0, places=1)

    def test_a_tap_that_fails_never_stops_the_recording(self) -> None:
        calls = []

        def tap(channel: str, data: bytes) -> None:
            calls.append(channel)
            raise RuntimeError("listener broke")

        recorder, record = self.recorder(tap=tap)
        with self.assertLogs("briefing_reader.meeting_audio", level="WARNING") as logs:
            self.run_for(recorder, 2.0, mic=tone(1.0))
        self.assertTrue(recorder.is_recording())
        self.assertEqual(len(calls), 1, "dropped after its first failure")
        self.assertTrue(any("live tap failed (RuntimeError)" in line for line in logs.output))
        recorder.stop()
        wav = (self.store.folder(record.id) / mt.AUDIO_FILES[mt.MIC]).read_bytes()[44:]
        self.assertEqual(len(wav), len(tone(1.0)))


class LiveRecordTests(unittest.TestCase):
    def test_the_live_fields_round_trip_and_old_records_load_as_before(self) -> None:
        record = mt.MeetingRecord(id="20261202-140000-abcd", live=True, audio_kept=False,
                                  live_settings={"helper": True, "summarise": False, "model": "distil-large-v3",
                                                 "bad": {"nested": 1}})
        again = mt.MeetingRecord.from_json(json.loads(json.dumps(record.to_json())))
        self.assertTrue(again.live)
        self.assertFalse(again.audio_kept)
        self.assertEqual(again.live_settings, {"helper": True, "summarise": False, "model": "distil-large-v3"})
        old = record.to_json()
        for key in ("live", "audio_kept", "live_settings"):
            old.pop(key)
        before = mt.MeetingRecord.from_json(old)
        self.assertEqual((before.live, before.audio_kept, before.live_settings), (False, True, {}))


class ListenerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.clock = Clock()

    def listener(self, speech: ScriptedSpeech, **kwargs) -> ml.LiveListener:
        self.lines: list[ml.LiveLine] = []
        self.partials: list[tuple[str, str]] = []
        self.states: list[str] = []
        kwargs.setdefault("folder", self.folder)
        return ml.LiveListener(speech, clock=self.clock.mono, meeting_id="20261202-140000-abcd",
                               on_line=self.lines.append, on_partial=lambda c, t: self.partials.append((c, t)),
                               on_status=self.states.append, **kwargs)

    def test_both_tracks_are_kept_apart_and_merged_into_turns(self) -> None:
        speech = ScriptedSpeech({4000: "Can you send the deck", 3000: "Sure I will send it tomorrow"})
        live = self.listener(speech)
        live.feed(mt.LOOPBACK, tone(2.0, 4000) + quiet(3.0))
        live.feed(mt.MIC, quiet(3.0) + tone(1.5, 3000) + quiet(1.0))
        self.assertEqual(live.pump(), 2)
        self.assertEqual([(l.channel, l.speaker, l.start, l.end) for l in self.lines],
                         [(mt.LOOPBACK, "Others", 0.0, 2.0), (mt.MIC, "You", 2.8, 4.5)])
        transcript = live.finish()
        self.assertEqual([turn["speaker"] for turn in transcript["turns"]], ["Others", "You"])
        self.assertEqual(transcript["turns"][1]["text"], "Sure I will send it tomorrow")
        saved = json.loads((self.folder / mt.TRANSCRIPT_FILE).read_text(encoding="utf-8"))
        self.assertEqual(saved, transcript)
        self.assertEqual((saved["version"], saved["kind"], saved["live"], saved["lines"]), (1, mt.KIND_CALL, True, 2))
        self.assertEqual(saved["speakers"], {mt.MIC: "You", mt.LOOPBACK: "Others"})

    def test_in_person_has_one_track_called_room(self) -> None:
        speech = ScriptedSpeech({4000: "Let us meet on Friday"})
        live = self.listener(speech, kind=mt.KIND_IN_PERSON)
        live.feed(mt.LOOPBACK, tone(1.0, 3000))                     # no such track in person: ignored
        live.feed(mt.MIC, tone(1.0) + quiet(0.6))
        live.pump()
        self.assertEqual([(l.channel, l.speaker) for l in self.lines], [(mt.MIC, "Room")])
        self.assertEqual(speech.heard, [4000])

    def test_an_echo_of_the_call_on_the_microphone_is_dropped(self) -> None:
        speech = ScriptedSpeech({4000: "Could you send me the report by Friday",
                                 3000: "could you send me the report by friday",
                                 2000: "Yes I will do that today"})
        live = self.listener(speech)
        live.feed(mt.LOOPBACK, tone(2.0, 4000) + quiet(6.0))
        live.feed(mt.MIC, quiet(0.2) + tone(2.0, 3000) + quiet(1.0) + tone(1.0, 2000) + quiet(3.8))
        live.pump()
        self.assertEqual([l.text for l in self.lines], ["Could you send me the report by Friday",
                                                        "Yes I will do that today"])
        self.assertEqual(live.echo_dropped, 1)

    def test_a_microphone_piece_waits_for_the_call_piece_it_may_echo(self) -> None:
        speech = ScriptedSpeech({4000: "We should book the room", 3000: "we should book the room"})
        live = self.listener(speech)
        live.feed(mt.LOOPBACK, tone(3.0, 4000))                      # still talking: open
        live.feed(mt.MIC, quiet(0.3) + tone(1.5, 3000) + quiet(1.2))  # closed, but the call piece is open
        self.assertEqual(live.pump(), 0)
        self.assertEqual(speech.heard, [], "held: nothing written down yet")
        live.feed(mt.LOOPBACK, quiet(0.6))
        live.feed(mt.MIC, quiet(0.6))
        live.pump()
        self.assertEqual(speech.heard, [4000, 3000], "the call audio first, then the microphone")
        self.assertEqual([l.channel for l in self.lines], [mt.LOOPBACK])
        self.assertEqual(live.echo_dropped, 1)

    def test_the_hold_ends_after_three_seconds_of_call_audio(self) -> None:
        speech = ScriptedSpeech({4000: "a long talk", 3000: "my own words"})
        live = self.listener(speech)
        live.feed(mt.MIC, tone(1.0, 3000) + quiet(0.6))
        live.feed(mt.LOOPBACK, tone(3.9, 4000))
        self.assertEqual(live.pump(), 0)
        live.feed(mt.LOOPBACK, tone(0.2, 4000))
        self.assertEqual(live.pump(), 1)
        self.assertEqual([l.text for l in self.lines], ["my own words"])

    def test_peek_shows_the_open_piece_once_a_second(self) -> None:
        speech = ScriptedSpeech(peek_text="  so we were   thinking ")
        live = self.listener(speech)
        live.feed(mt.MIC, tone(0.5))
        live.pump()
        self.assertEqual(self.partials, [(mt.MIC, "so we were thinking")])
        live.feed(mt.MIC, tone(0.3))
        self.clock.advance(0.5)
        live.pump()
        self.assertEqual(len(speech.peeks), 1, "not again within a second")
        self.clock.advance(0.6)
        live.pump()
        self.assertEqual(len(speech.peeks), 2)
        self.clock.advance(1.5)
        live.pump()
        self.assertEqual(len(speech.peeks), 2, "nothing new: no peek")

    def test_missing_speech_stops_asking_and_says_so(self) -> None:
        speech = ScriptedSpeech(error="model_missing")
        live = self.listener(speech)
        live.feed(mt.MIC, tone(1.0) + quiet(0.6) + tone(1.0) + quiet(0.6))
        live.pump()
        self.assertEqual(len(speech.heard), 1)
        self.assertEqual(self.states, [ml.ST_SPEECH_MISSING])
        self.assertEqual(live.error, "model_missing")
        live.feed(mt.MIC, tone(0.5))
        live.pump()
        self.assertEqual(speech.peeks, [])

    def test_pieces_that_keep_failing_say_so_and_recover(self) -> None:
        speech = ScriptedSpeech({4000: "hello there"}, error="timeout")
        live = self.listener(speech)
        live.feed(mt.MIC, (tone(1.0) + quiet(0.6)) * 3)
        live.pump()
        self.assertEqual(self.states, [ml.ST_FAILING])
        speech.error = ""
        live.feed(mt.MIC, tone(1.0) + quiet(0.6))
        live.pump()
        self.assertEqual(self.states, [ml.ST_FAILING, ml.ST_LISTENING])
        self.assertEqual(len(self.lines), 1)

    def test_finish_writes_down_the_open_piece(self) -> None:
        speech = ScriptedSpeech({4000: "last words"})
        live = self.listener(speech)
        live.feed(mt.MIC, tone(2.0))
        live.pump()
        self.assertEqual(self.lines, [])
        transcript = live.finish()
        self.assertEqual([turn["text"] for turn in transcript["turns"]], ["last words"])
        live.close()
        self.assertTrue(speech.closed)

    def test_the_worker_thread_writes_down_and_finish_drains_it(self) -> None:
        speech = ScriptedSpeech({4000: "first", 3000: "second"})
        live = self.listener(speech)
        got = threading.Event()
        live._on_line = lambda line: got.set()
        live.run_thread()
        live.feed(mt.MIC, tone(1.0, 4000) + quiet(0.6))
        self.assertTrue(got.wait(5.0))
        live.feed(mt.MIC, tone(1.0, 3000))
        transcript = live.finish(timeout_s=5.0)
        self.assertEqual([turn["text"] for turn in transcript["turns"]], ["first second"])
        self.assertFalse(live._thread.is_alive())

    def test_the_transcript_is_saved_as_the_call_goes(self) -> None:
        speech = ScriptedSpeech({4000: "one"})
        live = self.listener(speech)
        live.feed(mt.MIC, tone(1.0) + quiet(0.6))
        live.pump()
        path = self.folder / mt.TRANSCRIPT_FILE
        self.assertTrue(path.is_file(), "the first line is saved at once")
        live.feed(mt.MIC, tone(1.0) + quiet(0.6))
        live.pump()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["lines"], 1, "not again within 5 s")
        self.clock.advance(5.0)
        live.pump()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["lines"], 2)

    def test_logs_never_carry_the_words(self) -> None:
        speech = ScriptedSpeech({4000: f"send {MARKER} the file", 3000: f"send {MARKER} the file"},
                                peek_text=MARKER)
        live = self.listener(speech)
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            live.feed(mt.LOOPBACK, tone(1.0, 4000) + quiet(0.6))
            live.feed(mt.MIC, tone(0.5, 3000))
            live.pump()
            live.feed(mt.MIC, quiet(0.6))
            live.pump()
            live.finish()
        self.assertTrue(logs.output)
        self.assertEqual(live.echo_dropped, 1)
        self.assertFalse([line for line in logs.output if MARKER in line.casefold()])
        self.assertIn(MARKER, (self.folder / mt.TRANSCRIPT_FILE).read_text(encoding="utf-8"))


class EchoRuleTests(unittest.TestCase):
    def test_echo_needs_most_of_the_words(self) -> None:
        self.assertTrue(ml.echo_of("Send the deck by Friday", ["could you send the deck by friday please"]))
        self.assertFalse(ml.echo_of("I'll send the budget on Monday", ["send the deck by friday"]))
        self.assertTrue(ml.echo_of("okay", ["okay then"]))
        self.assertFalse(ml.echo_of("okay sure", ["okay then"]))
        self.assertFalse(ml.echo_of("anything", []))
        self.assertFalse(ml.echo_of("", ["anything"]))


class _CrashOnceProc:
    """A speech process stand-in: ready, then (``crash``) its output ends at the first clip, as a crash would."""

    def __init__(self, crash: bool) -> None:
        self.crash = crash
        self.lines: queue.Queue = queue.Queue()
        self.lines.put(b'{"ready": true, "load_ms": 5, "device": "cpu"}\n')
        self.code: int | None = None
        outer = self

        class _In:
            buffer = b""

            def write(self, data: bytes) -> None:
                self.buffer += data
                while len(self.buffer) >= 4:
                    (size,) = struct.unpack("<I", self.buffer[:4])
                    if len(self.buffer) < 4 + size:
                        return
                    self.buffer = self.buffer[4 + size:]
                    if size == 0:
                        outer._end(0)
                    elif outer.crash:
                        outer._end(1)
                    else:
                        outer.lines.put(b'{"ok": true, "text": "after the restart", "ms": 9, "device": "cpu"}\n')

            def flush(self) -> None:
                pass

            def close(self) -> None:
                pass

        self.stdin = _In()

    def _end(self, code: int) -> None:
        self.code = code
        self.lines.put(None)

    @property
    def stdout(self):
        while True:
            line = self.lines.get()
            if line is None:
                return
            yield line

    def poll(self):
        return self.code

    def kill(self) -> None:
        if self.code is None:
            self._end(-9)

    def wait(self, timeout=None):
        return self.code


class WorkerRestartTests(unittest.TestCase):
    def test_the_speech_process_is_started_again_once_after_a_crash(self) -> None:
        procs: list[_CrashOnceProc] = []

        def spawn(_command):
            proc = _CrashOnceProc(crash=not procs)
            procs.append(proc)
            return proc

        client = SpeechClient(Path("C:/models/faster-distil-whisper-large-v3"), spawn=spawn, idle_s=ml.LIVE_IDLE_S,
                              ready_timeout_s=5.0, answer_timeout_s=5.0)
        live = ml.LiveListener(client, clock=Clock().mono)
        live.feed(mt.MIC, tone(1.0) + quiet(0.6))
        self.assertEqual(live.pump(), 1)
        self.assertEqual(len(procs), 2)
        self.assertEqual([l.text for l in live.lines], ["after the restart"])
        live.close()

    def test_live_client_uses_the_live_model_and_never_goes_idle_in_a_call(self) -> None:
        client = ml.live_client(Path("C:/models"))
        command = client._command()
        self.assertEqual(Path(command[command.index("--model") + 1]).name, "faster-distil-whisper-large-v3")
        self.assertEqual(float(command[command.index("--idle-s") + 1]), ml.LIVE_IDLE_S)
        self.assertFalse(client.running())


if __name__ == "__main__":
    logging.disable(logging.NOTSET)
    unittest.main()
