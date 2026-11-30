"""Faster spoken replies (2026-11-30): a reply is made and played sentence by sentence (the first starts playing while
the next is made), an Ask's first sentence is said while the say is still being written, the calendars are read as the
microphone opens, the acknowledgements' audio is made at start-up, and one log line says how long the answer's voice
took. The local voice is a fake that writes short tone WAVs; no sound, no network, no Claude Code.
"""

from __future__ import annotations

import logging
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from briefing_reader import home, local_voice as lv, persona, ui, voice_fx
from briefing_reader.models import AudioSegment, SectionAudio
from briefing_reader.speech import KIND_ACK, KIND_REPLY, SayWorker, say_section
from briefing_reader.voice_ui import AssistantVoice, UtterancePlayer
from tests.test_local_voice import tone_wav
from tests.test_local_voice_app import FakeLocal, StubSynth
from tests.test_tts import FakeClock, entry, make_section
from tests.ui_fakes import AppHarness, fonts, settle, wait_for

_app: QApplication | None = None

S1 = "Friday has your sync at two."
S2 = "It is waiting for your approval before anything goes out to the people involved."
S3 = "I can also move it to Monday if Friday no longer suits you at all, sir."
REPLY = f"{S1} {S2} {S3}"


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_speed", "-platform", "offscreen"])
    fonts()


class OrderedLocal(FakeLocal):
    """FakeLocal that says when each piece was made, in the order of everything else a test records."""

    def __init__(self, order: list, **kwargs) -> None:
        super().__init__(**kwargs)
        self.order = order
        self.is_idle = True
        self.waits: list = []

    def idle(self) -> bool:
        return self.is_idle

    def synthesize(self, text, out, *, voice, speed, gain, urgent, most_wait_s=None):
        self.order.append(("made", text))
        self.waits.append(most_wait_s)
        return super().synthesize(text, out, voice=voice, speed=speed, gain=gain, urgent=urgent)


class SynthTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.clock = FakeClock()
        self.order: list = []
        self.local = OrderedLocal(self.order)

    def synth(self, **kwargs) -> StubSynth:
        kwargs.setdefault("engine", "local")
        kwargs.setdefault("urgent", True)
        kwargs.setdefault("local", self.local)
        return StubSynth(self.out, self.clock, **kwargs)


class SpeechChunksTests(unittest.TestCase):
    def test_each_sentence_of_a_longer_reply_is_a_piece(self) -> None:
        self.assertEqual(lv.speech_chunks(REPLY), [S1, S2, S3])

    def test_a_reply_of_one_sentence_is_one_piece(self) -> None:
        self.assertEqual(lv.speech_chunks("Yes, sir."), ["Yes, sir."])
        self.assertEqual(lv.speech_chunks(""), [])

    def test_a_very_short_first_sentence_takes_the_next_with_it(self) -> None:
        self.assertEqual(len(lv.speech_chunks("Yes. Done. " + S2)), 1)

    def test_a_very_long_first_sentence_is_cut_at_a_comma_so_the_voice_starts_soon(self) -> None:
        long = ("Well, since you ask about Friday, which is a day I have looked at with some care, the only thing on "
                "it is the sync at two, and nothing else turns up all day long really.")
        chunks = lv.speech_chunks(long)
        self.assertEqual(len(chunks), 2)
        self.assertLessEqual(len(chunks[0]), lv.FIRST_CHUNK_MAX)
        self.assertTrue(chunks[0].endswith(","))
        self.assertEqual(" ".join(chunks), long)

    def test_no_piece_is_made_much_longer_than_the_one_playing_before_it(self) -> None:
        sentence = "This sentence has some words in it, sir."
        chunks = lv.speech_chunks(" ".join([sentence] * 20))
        for before, after in zip(chunks, chunks[1:]):
            self.assertLessEqual(len(after), max(lv.CHUNK_GROWTH * len(before), len(sentence)))
            self.assertLessEqual(len(after), lv.GROUP_CHARS)

    def test_the_first_whole_sentence_of_a_say_still_being_written(self) -> None:
        self.assertEqual(lv.leading_sentence("Right, sir. Friday"), "Right, sir.")
        self.assertEqual(lv.leading_sentence("Right, sir."), "")                      # the next has not begun
        self.assertEqual(lv.leading_sentence("It costs 3.5 dollars and more"), "")
        self.assertEqual(lv.leading_sentence("Dr. Smith will call. Then"), "Dr. Smith will call.")
        self.assertEqual(lv.leading_sentence("Is it Friday? Yes"), "Is it Friday?")
        self.assertEqual(persona.ask_say_first("Right, sir. Friday"), "Right, sir.")
        quote = 'Sam wrote "send it now. Then'
        self.assertEqual(persona.ask_say_first(quote, read_mail=True), "")           # an email's words may follow
        self.assertEqual(persona.ask_say_first(quote), 'Sam wrote "send it now.')


class FirstSentenceFirstTests(SynthTestCase):
    def test_the_first_sentence_is_handed_over_before_the_others_audio_is_made(self) -> None:
        synth = self.synth()
        self.assertTrue(synth.streams_parts)
        parts: list[SectionAudio] = []

        def on_part(audio: SectionAudio) -> bool:
            self.order.append(("part", len(audio.segments)))
            parts.append(audio)
            return True

        audio = synth.synthesize_section(make_section(entry(REPLY)), on_part=on_part)
        self.assertEqual(self.order, [("made", S1), ("part", 1), ("made", S2), ("part", 2), ("made", S3)])
        self.assertEqual([len(part.segments) for part in parts], [1, 2])
        self.assertEqual(len(audio.segments), 3)                       # the whole, for the end
        self.assertEqual(audio.segments[:1], parts[0].segments)        # the same files the first part played
        self.assertEqual(audio.engine, "local")
        timeline = voice_fx.timeline_from_audio(audio)
        self.assertEqual([word for _s, _e, word in timeline.words], REPLY.split())   # the words run on across the pieces

    def test_a_part_that_returns_false_makes_nothing_more(self) -> None:
        synth = self.synth()
        audio = synth.synthesize_section(make_section(entry(REPLY)), on_part=lambda _audio: False)
        self.assertEqual(self.order, [("made", S1)])
        self.assertEqual(len(audio.segments), 1)

    def test_a_reply_of_one_sentence_or_no_callback_is_made_whole_as_before(self) -> None:
        synth = self.synth()
        calls: list = []
        synth.synthesize_section(make_section(entry("Right away, sir.")), on_part=calls.append)
        self.assertEqual((calls, len(self.order)), ([], 1))
        self.order.clear()
        audio = synth.synthesize_section(make_section(entry(REPLY)))
        self.assertEqual(len(audio.segments), 1)                       # one segment, as before
        self.assertEqual(len(self.order), 1)                           # (one request: the whole of it is made first)

    def test_other_voices_make_a_line_whole(self) -> None:
        for kwargs in ({"urgent": False}, {"engine": "online"}, {"local": FakeLocal(reason="model_missing")}):
            with self.subTest(**{key: str(value)[:20] for key, value in kwargs.items()}):
                synth = self.synth(**kwargs)
                self.assertFalse(synth.streams_parts)
                calls: list = []
                audio = synth.synthesize_section(make_section(entry(REPLY)), on_part=calls.append)
                self.assertEqual(calls, [])
                self.assertEqual(len(audio.segments), 1)

    def test_it_is_logged_per_piece_without_the_words(self) -> None:
        synth = self.synth()
        with self.assertLogs("briefing_reader.tts", level="INFO") as logs:
            synth.synthesize_section(make_section(entry(REPLY)), on_part=lambda _audio: True)
        text = "\n".join(logs.output)
        self.assertEqual(text.count("Voice: line audio"), 3)
        self.assertIn("3 of 3 piece(s)", text)
        self.assertNotIn("Friday", text)


class SayWorkerPartsTests(SynthTestCase):
    def worker(self, results: list) -> SayWorker:
        done = threading.Event()
        self.done = done

        def on_result(seq, audio, error, final=True) -> None:
            results.append((seq, len(audio.segments) if audio is not None else None, error, final))
            if final:
                done.set()

        worker = SayWorker(lambda: self.synth(), on_result)
        worker.start()
        self.addCleanup(worker.stop)
        return worker

    def test_parts_then_the_whole_reach_the_callback(self) -> None:
        results: list = []
        worker = self.worker(results)
        worker.stream_parts(1)
        worker.submit(1, REPLY)
        self.assertTrue(self.done.wait(10))
        self.assertEqual(results, [(1, 1, None, False), (1, 2, None, False), (1, 3, None, True)])

    def test_a_line_not_asked_for_in_parts_is_one_result_as_before(self) -> None:
        results: list = []
        worker = self.worker(results)
        worker.submit(1, REPLY)
        self.assertTrue(self.done.wait(10))
        self.assertEqual(results, [(1, 1, None, True)])

    def test_forgotten_during_the_first_sentence_the_rest_is_never_made(self) -> None:
        results: list = []
        holder: dict = {}

        def on_result(seq, audio, error, final=True) -> None:
            results.append((seq, len(audio.segments), final))
            if not final and len(audio.segments) == 1:
                holder["worker"].forget(seq)               # Stop / a new request while the first sentence plays
            if final:
                self.done.set()

        self.done = threading.Event()
        worker = holder["worker"] = SayWorker(lambda: self.synth(), on_result)
        worker.start()
        self.addCleanup(worker.stop)
        worker.stream_parts(1)
        worker.submit(1, REPLY)
        self.assertTrue(self.done.wait(10))
        self.assertEqual(self.order, [("made", S1)])
        self.assertEqual(results, [(1, 1, False), (1, 1, True)])

    def test_a_three_argument_callback_still_works(self) -> None:
        results: list = []
        done = threading.Event()
        worker = SayWorker(lambda: self.synth(), lambda seq, audio, error: (results.append(seq), done.set()))
        worker.start()
        self.addCleanup(worker.stop)
        worker.submit(1, "Right away, sir.")
        self.assertTrue(done.wait(10))
        self.assertEqual(results, [1])


class AckAudioTests(SynthTestCase):
    def test_a_prewarmed_line_is_never_made_again(self) -> None:
        synth = self.synth()
        self.assertTrue(synth.prewarm("One moment, sir."))
        self.assertEqual(self.order, [("made", "One moment, sir.")])
        audio = synth.synthesize_section(say_section(1, "One moment, sir."))
        self.assertEqual(len(audio.segments), 1)
        self.assertEqual(len(self.order), 1)                           # it came from what was made at start-up
        self.assertTrue(synth.prewarm("One moment, sir."))             # twice is fine
        self.assertEqual(len(self.order), 1)

    def test_it_waits_until_the_local_voice_is_loaded_and_free_and_never_waits_for_it(self) -> None:
        synth = self.synth()
        self.local.is_idle = False
        self.assertFalse(synth.prewarm("On it, sir."))
        self.assertEqual(self.order, [])                               # nothing asked of a voice that is loading or busy
        self.local.is_idle = True
        self.assertTrue(synth.prewarm("On it, sir."))
        self.assertEqual(self.local.waits, [0.0])                      # (and if it turned busy meanwhile: no wait)

    def test_another_voice_has_nothing_to_keep(self) -> None:
        self.assertTrue(self.synth(engine="online").prewarm("On it, sir."))
        self.assertEqual(self.order, [])

    def test_the_worker_makes_them_when_nothing_else_waits_and_tries_again_while_the_voice_loads(self) -> None:
        tried: list[str] = []
        answers = [False, False, True, True]

        class Warm:
            def synthesize_section(self, section):
                raise AssertionError("no job was asked for")

            def prewarm(self, text):
                tried.append(text)
                return answers.pop(0)

            def close(self):
                pass

        worker = SayWorker(Warm, lambda *args: None)
        worker.WARM_EVERY_S = 0.02
        worker.start()
        self.addCleanup(worker.stop)
        worker.warm(["One moment, sir.", "On it, sir."])
        self.assertTrue(wait_for(lambda: len(tried) == 4))
        self.assertEqual(tried, ["One moment, sir."] * 3 + ["On it, sir."])

    def test_a_job_that_arrives_during_a_warm_up_waits_for_that_one_line_only(self) -> None:
        order: list = []
        release = threading.Event()

        class Synth:
            def synthesize_section(self, section):
                order.append(("job", section.key))
                return SectionAudio(section.key, (AudioSegment(Path("x.wav"), 10, ()),))

            def prewarm(self, text):
                release.wait(2)
                order.append(("warm", text))
                return True

            def close(self):
                pass

        done = threading.Event()
        worker = SayWorker(Synth, lambda *args: done.set())
        worker.WARM_EVERY_S = 0.02
        worker.start()
        self.addCleanup(worker.stop)
        worker.warm(["One moment, sir.", "On it, sir."])
        worker.submit(7, "Hello.")                                     # while the first warm-up is still being made
        release.set()
        self.assertTrue(done.wait(5))
        self.assertTrue(wait_for(lambda: len(order) == 3))
        self.assertEqual(order, [("warm", "One moment, sir."), ("job", "say-7"), ("warm", "On it, sir.")])

    def test_the_voice_hands_its_worker_the_scrubbed_lines(self) -> None:
        worker = SimpleNamespace(warm=mock.Mock())
        voice = AssistantVoice(worker=worker, player=FakePlayer(), briefing_player=lambda: None)
        self.addCleanup(voice.shutdown)
        voice.prewarm(["One moment,   sir.", "On it, sir."])
        worker.warm.assert_called_once_with(["One moment, sir.", "On it, sir."])
        plain = AssistantVoice(worker=SimpleNamespace(), player=FakePlayer(), briefing_player=lambda: None)
        self.addCleanup(plain.shutdown)
        plain.prewarm(["x"])                                           # a worker without warm: nothing, no error

    def test_the_local_voice_client_is_idle_only_when_loaded_and_not_busy(self) -> None:
        client = lv.LocalVoiceClient(self.out, self.out)
        self.assertFalse(client.idle())                                # no process
        client._proc = SimpleNamespace(poll=lambda: None)
        self.assertTrue(client.idle())
        client._busy = True                                            # loading, or making a line
        self.assertFalse(client.idle())

    def test_every_acknowledgement_is_warmed_when_the_apps_voice_is_made(self) -> None:
        app = AppHarness(self)
        made: list = []

        class Worker:
            def __init__(self, factory, on_result) -> None:
                made.append(self)
                self.warmed: list = []

            def start(self) -> None:
                pass

            def stop(self) -> None:
                pass

            def warm(self, texts) -> None:
                self.warmed = list(texts)

        with mock.patch.object(ui, "SayWorker", Worker), mock.patch("briefing_reader.voice_ui.UtterancePlayer",
                                                                       lambda *args, **kwargs: FakePlayer()):
            voice = app.c._create_voice()
        self.addCleanup(voice.shutdown)
        address = app.c.config.assistant.address
        self.assertEqual(made[0].warmed, [persona.scrub_for_speech(persona.with_address(ack, address))
                                          for ack in persona.ACKS])
        self.assertEqual(len(persona.ACKS), 4)


class FakePlayer(QObject):
    """A player of utterances that keeps what it was told (speech: parts)."""

    finished = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.seq: int | None = None
        self.played: list[tuple[int, int]] = []
        self.extended: list[tuple[int, int, bool]] = []
        self.open: list[int] = []
        self.stops = 0

    @property
    def playing(self) -> bool:
        return self.seq is not None

    def play(self, seq, audio) -> None:
        self.seq = seq
        self.played.append((seq, len(audio.segments)))

    def hold_open(self, seq) -> None:
        self.open.append(seq)

    def extend(self, seq, audio, final) -> None:
        self.extended.append((seq, len(audio.segments), final))

    def stop(self) -> None:
        self.stops += 1
        self.seq = None

    def end(self) -> None:
        seq, self.seq = self.seq, None
        self.finished.emit(seq)


class PartsWorker:
    def __init__(self) -> None:
        self.submitted: list[tuple[int, str]] = []
        self.streamed: list[int] = []
        self.forgotten: list[int] = []

    def stream_parts(self, seq: int) -> None:
        self.streamed.append(seq)

    def submit(self, seq: int, text: str, within_s=None) -> None:
        self.submitted.append((seq, text))

    def forget(self, seq: int) -> None:
        self.forgotten.append(seq)

    def stop(self) -> None:
        pass


def parts(seq: int, count: int) -> SectionAudio:
    segments = tuple(AudioSegment(Path(f"say-{seq}-{index}.wav"), 1000, ((0, 0),),
                                  words=((0, 400, "one"), (500, 900, "two"))) for index in range(count))
    return SectionAudio(f"say-{seq}", segments, engine="local")


class VoicePartsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.worker, self.player = PartsWorker(), FakePlayer()
        self.voice = AssistantVoice(worker=self.worker, player=self.player, briefing_player=lambda: None,
                                    tick_ms=20)
        self.addCleanup(self.voice.shutdown)
        self.spoken: list[str] = []
        self.grew: list[str] = []
        self.voice.speakingChanged.connect(self.spoken.append)
        self.voice.audioGrew.connect(self.grew.append)

    def say(self, text: str = REPLY, key: str = "ask-say") -> int:
        self.assertTrue(self.voice.say(KIND_REPLY, text, key=key))
        return self.worker.submitted[-1][0]

    def test_only_a_reply_is_asked_for_in_parts(self) -> None:
        reply = self.say()
        self.assertEqual(self.worker.streamed, [reply])
        self.assertTrue(self.voice.say(KIND_ACK, "One moment, sir."))
        self.assertEqual(self.worker.streamed, [reply])

    def test_the_first_sentence_starts_playing_and_the_rest_follows_it(self) -> None:
        seq = self.say()
        self.voice.on_audio(seq, parts(seq, 1), None, False)
        self.assertEqual(self.player.played, [(seq, 1)])               # it plays at once, before the others are made
        self.assertEqual(self.player.open, [seq])
        self.assertEqual(self.spoken, [REPLY])                         # the line is announced once, whole
        self.assertTrue(self.voice.current().open)
        self.voice.on_audio(seq, parts(seq, 2), None, False)
        self.voice.on_audio(seq, parts(seq, 3), None, True)
        self.assertEqual(self.player.extended, [(seq, 2, False), (seq, 3, True)])
        self.assertFalse(self.voice.current().open)
        self.assertEqual(self.grew, [REPLY, REPLY])
        self.assertEqual(self.spoken, [REPLY])                         # (not again)
        self.player.end()
        self.assertEqual(self.spoken, [REPLY, ""])

    def test_the_timeline_covers_the_whole_line_while_the_rest_is_made(self) -> None:
        seq = self.say("One two three four. Five six seven eight.")
        self.voice.on_audio(seq, parts(seq, 1), None, False)
        short = voice_fx.timeline_from_audio(parts(seq, 1))
        estimated = self.voice.timeline()
        self.assertEqual(short.duration_ms, 1000)
        self.assertEqual(estimated.duration_ms, 4000)                  # 8 words at the pace of the first 2
        self.voice.on_audio(seq, parts(seq, 2), None, True)
        self.assertEqual(self.voice.timeline().duration_ms, 2000)      # the real one once it is all made

    def test_stop_during_the_first_sentence_stops_the_rest(self) -> None:
        seq = self.say()
        self.voice.on_audio(seq, parts(seq, 1), None, False)
        self.voice.stop_key("ask-say")
        self.assertEqual(self.player.stops, 1)
        self.assertIn(seq, self.worker.forgotten)                      # the worker makes no more of it
        self.voice.on_audio(seq, parts(seq, 2), None, False)           # one that was on its way
        self.voice.on_audio(seq, parts(seq, 3), None, True)
        self.assertEqual(self.player.extended, [])
        self.assertEqual(self.player.played, [(seq, 1)])
        self.assertEqual(self.grew, [])

    def test_a_new_request_cancelling_the_key_before_the_first_sentence_is_ready_drops_everything(self) -> None:
        seq = self.say()
        self.voice.cancel_key("ask-say")
        self.assertIn(seq, self.worker.forgotten)
        self.voice.on_audio(seq, parts(seq, 1), None, False)
        self.assertEqual(self.player.played, [])

    def test_the_rest_failing_leaves_what_was_made_to_be_said_and_ends(self) -> None:
        seq = self.say()
        self.voice.on_audio(seq, parts(seq, 1), None, False)
        self.voice.on_audio(seq, None, "Speech synthesis failed (TtsError)", True)
        self.assertEqual(self.player.extended, [(seq, 1, True)])       # the player ends after the first sentence
        self.assertFalse(self.voice.current().open)

    def test_a_first_sentence_waiting_in_the_queue_gets_the_rest_before_it_starts(self) -> None:
        busy = self.say("Right away, sir.", key="a")
        self.voice.on_audio(busy, parts(busy, 1), None, True)          # the one playing now
        seq = self.say()
        self.voice.on_audio(seq, parts(seq, 1), None, False)
        self.voice.on_audio(seq, parts(seq, 3), None, True)            # all made before its turn
        self.player.end()
        self.assertEqual(self.player.played[-1], (seq, 3))
        self.assertEqual(self.player.open, [])                         # nothing more is on its way

    def test_a_stale_open_line_does_not_hold_the_voice_after_it_was_dropped_by_a_newer_reply(self) -> None:
        old = self.say()
        self.voice.on_audio(old, parts(old, 1), None, False)
        self.voice.stop_key("ask-say")
        new = self.say("Thursday it is, sir.")
        self.voice.on_audio(new, parts(new, 1), None, True)
        self.assertEqual(self.player.played[-1], (new, 1))
        self.assertEqual(self.player.open, [old])


class FakeMedia:
    """The media player of an UtterancePlayer: it plays nothing, it only keeps its source."""

    def __init__(self) -> None:
        self._source = QUrl()
        self.plays = 0

    def source(self):
        return self._source

    def setSource(self, url) -> None:
        self._source = url

    def play(self) -> None:
        self.plays += 1

    def stop(self) -> None:
        pass

    def playbackState(self):
        return QMediaPlayer.PlaybackState.PlayingState


class UtterancePlayerPartsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.player = UtterancePlayer(volume=0.0)
        self.player._player = self.media = FakeMedia()
        self.addCleanup(self.player.deleteLater)
        self.ended: list[int] = []
        self.player.finished.connect(self.ended.append)

    def audio(self, count: int) -> SectionAudio:
        segments = []
        for index in range(count):
            path = self.dir / f"s{index}.wav"
            tone_wav(path, 500)
            segments.append(AudioSegment(path, 500, ((0, 0),), words=((0, 400, "word"),)))
        return SectionAudio("say-1", tuple(segments), engine="local")

    def play_to_end_of_file(self) -> None:
        self.player._on_media_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.player._on_media_status(QMediaPlayer.MediaStatus.EndOfMedia)

    def test_it_waits_for_the_next_sentence_instead_of_ending(self) -> None:
        self.player.play(1, self.audio(1))
        self.player.hold_open(1)
        self.play_to_end_of_file()
        self.assertEqual(self.ended, [])                               # all it had is played: it waits
        self.assertTrue(self.player.playing)
        self.assertEqual(self.player.position_ms(), 500)               # (the caption stays where the voice is)
        self.player.extend(1, self.audio(2), False)
        self.assertEqual(Path(self.media.source().toLocalFile()), self.dir / "s1.wav")
        self.assertEqual(self.player.timeline().duration_ms, 1000)
        self.play_to_end_of_file()
        self.assertEqual(self.ended, [])
        self.player.extend(1, self.audio(2), True)                     # nothing more comes: it ends
        self.assertEqual(self.ended, [1])
        self.assertFalse(self.player.playing)

    def test_the_next_sentence_made_before_the_first_ended_plays_straight_after_it(self) -> None:
        self.player.play(1, self.audio(1))
        self.player.hold_open(1)
        self.player.extend(1, self.audio(2), True)
        self.play_to_end_of_file()
        self.assertEqual(Path(self.media.source().toLocalFile()), self.dir / "s1.wav")
        self.play_to_end_of_file()
        self.assertEqual(self.ended, [1])

    def test_without_a_hold_open_it_ends_as_before(self) -> None:
        self.player.play(1, self.audio(1))
        self.play_to_end_of_file()
        self.assertEqual(self.ended, [1])

    def test_stop_while_it_waits_ends_it_quietly(self) -> None:
        self.player.play(1, self.audio(1))
        self.player.hold_open(1)
        self.play_to_end_of_file()
        self.player.stop()
        self.assertFalse(self.player.playing)
        self.player.extend(1, self.audio(2), True)                     # late: nothing plays, nothing ends
        self.assertEqual((self.ended, self.player.playing), ([], False))


class CaptionRetimeTests(unittest.TestCase):
    def test_the_words_are_timed_again_from_the_longer_timeline(self) -> None:
        captions = home.CaptionView()
        self.addCleanup(captions.deleteLater)
        text = "One two three four five six."
        first = voice_fx.with_rest_estimated(voice_fx.VoiceTimeline(words=((0, 300, "one"), (400, 700, "two")),
                                                                    duration_ms=800), text)
        captions.say(text, timeline=first, position=lambda: 0)
        before = captions.word_times()
        longer = voice_fx.VoiceTimeline(words=tuple((index * 450, index * 450 + 300, word)
                                                    for index, word in enumerate(text.split())), duration_ms=2700)
        captions.retime(longer)
        self.assertEqual(captions.word_times(), [0, 450, 900, 1350, 1800, 2250])
        self.assertNotEqual(before, captions.word_times())
        self.assertEqual(captions.full_text(), text)

    def test_the_rest_is_spread_over_the_estimated_time_not_squeezed_into_the_first_part(self) -> None:
        text = "One two three four five six seven eight."
        head = voice_fx.VoiceTimeline(words=((0, 300, "one"), (400, 700, "two")), duration_ms=800)
        estimated = voice_fx.with_rest_estimated(head, text)
        self.assertEqual(estimated.duration_ms, 3200)
        times = voice_fx.word_times(text.split(), estimated)
        self.assertEqual(times[:2], [0, 400])
        self.assertGreater(times[-1], 2000)
        self.assertIs(voice_fx.with_rest_estimated(head, "one two"), head)   # nothing left to estimate

    def test_a_line_not_timed_by_the_voice_is_left_alone(self) -> None:
        captions = home.CaptionView()
        self.addCleanup(captions.deleteLater)
        captions.say("One two three.", spoken=False)
        captions.retime(voice_fx.VoiceTimeline(words=((0, 100, "one"),), duration_ms=100))
        self.assertEqual(captions.word_times(), [])


class AppTestCase(unittest.TestCase):
    def make(self, **kwargs) -> AppHarness:
        app = AppHarness(self, **kwargs)
        app.reading(autoplay=False)
        self.app, self.c = app, app.c
        self.voice = app.voice
        return app

    def replies(self) -> list[tuple[str, str]]:
        return [(text, key) for kind, text, key in self.voice.said if kind == KIND_REPLY]

    def write(self, text: str, *, complete: bool = False, number: int = 1, seq: int = 1, mail: bool = False) -> None:
        shown = persona.ask_say_shown(text, complete=complete, read_mail=mail)
        self.c._on_ask_say(seq, number, text, shown, complete, mail)
        settle()


class SaidWhileWrittenTests(AppTestCase):
    def test_the_first_sentence_is_said_before_the_say_is_whole_and_the_rest_after(self) -> None:
        self.make(runs=())
        self.write("Friday has your sync at two, sir.")
        self.assertEqual(self.replies(), [])                           # one sentence, not whole yet
        self.write("Friday has your sync at two, sir. It")
        self.assertEqual(self.replies(), [("Friday has your sync at two, sir.", ui.ASK_SAY_KEY)])
        self.write("Friday has your sync at two, sir. It is waiting ")
        self.assertEqual(len(self.replies()), 1)                       # said once
        self.write("Friday has your sync at two, sir. It is waiting for your OK.", complete=True)
        self.assertEqual(self.replies(), [("Friday has your sync at two, sir.", ui.ASK_SAY_KEY),
                                          ("It is waiting for your OK.", ui.ASK_SAY_KEY)])
        self.assertEqual(self.c._say_stream.early, "Friday has your sync at two, sir. It is waiting for your OK.")

    def test_a_first_sentence_that_claims_something_was_done_waits_for_the_final_answer(self) -> None:
        self.make(runs=())
        self.write("Done, sir. I have moved Jarvis test sync to Friday. Anything else")
        self.assertEqual(self.replies(), [])
        self.write("Done, sir. I have moved Jarvis test sync to Friday. Anything else?", complete=True)
        self.assertEqual(self.replies(), [])                           # the whole fails the guard too

    def test_a_say_that_fails_the_guard_later_drops_the_rest_it_never_started(self) -> None:
        self.make(runs=())
        self.write("Right, sir. I have moved Jarvis test sync to Friday")
        self.assertEqual(self.replies(), [("Right, sir.", ui.ASK_SAY_KEY)])
        self.write("Right, sir. I have moved Jarvis test sync to Friday at two.", complete=True)
        self.assertEqual(self.replies(), [("Right, sir.", ui.ASK_SAY_KEY)])   # no rest: the final answer's words win
        self.assertEqual(self.c._say_stream.early, "")

    def test_a_first_sentence_that_repeats_a_memory_note_is_not_said(self) -> None:
        self.make(runs=())
        self.c._memory_spoken_guard = lambda: ("Ana is the project lead for Northwind",)
        self.write("Ana is the project lead for Northwind, sir. Anything else")
        self.assertEqual(self.replies(), [])

    def test_the_first_sentence_of_a_say_that_follows_a_mail_read_is_never_a_quotation(self) -> None:
        self.make(runs=())
        self.write('Sam wrote "Can you confirm the budget by Friday please. Thanks', mail=True)
        self.assertEqual(self.replies(), [])
        self.write('Sam wrote "Can you confirm the budget by Friday please?" He is waiting, sir. Shall', mail=True)
        self.assertEqual(self.replies(), [])                           # the sentence quotes a passage: never said

    def test_a_second_run_replaces_the_first_runs_say(self) -> None:
        self.make(runs=())
        self.write("Let me look for that email, sir. One")
        self.assertEqual(len(self.replies()), 1)
        self.write("Sam wants it by Friday, sir. That", number=2)
        self.assertIn(ui.ASK_SAY_KEY, self.voice.cancelled)            # what the first still had to say goes
        self.assertEqual(self.replies()[-1], ("Sam wants it by Friday, sir.", ui.ASK_SAY_KEY))
        self.write("Sam wants it by Friday, sir. That is all.", number=2, complete=True)
        self.assertEqual(self.replies()[-1], ("That is all.", ui.ASK_SAY_KEY))

    def test_nothing_is_said_when_muted_or_replies_are_off(self) -> None:
        import dataclasses

        self.make(runs=())
        self.voice.set_muted(True)
        self.write("Right, sir. Friday has your sync")
        self.assertEqual(self.voice.said, [])
        self.voice.set_muted(False)
        self.c.config = dataclasses.replace(self.c.config, assistant=dataclasses.replace(
            self.c.config.assistant, speak_replies=False))
        self.write("Right, sir. Friday has your sync at", seq=2)
        self.assertEqual(self.voice.said, [])

    def test_the_final_answer_that_differs_still_wins(self) -> None:
        self.make(runs=())
        self.write("Right, sir. Friday has your sync")
        self.assertEqual(self.replies(), [("Right, sir.", ui.ASK_SAY_KEY)])
        outcome = SimpleNamespace(ok=True, say="Thursday has your sync at two, sir.", question="", cards=(), runs=1,
                                  mail=None, duration_ms=1500, agent_task="", research=None, local=None)
        with mock.patch.object(ui.AppController, "_jarvis"), mock.patch("briefing_reader.ask_ui.AskController._answer",
                                                                         return_value="x"):
            self.c._converse_ask(outcome)
        self.assertIn(ui.ASK_SAY_KEY, self.voice.stopped_keys)         # the first sentence goes
        self.assertEqual(self.replies()[-1], ("Thursday has your sync at two, sir.", ""))


class ListeningReadsCalendarsTests(AppTestCase):
    def test_the_microphone_opening_reads_the_calendars_ahead_when_the_read_is_old(self) -> None:
        from briefing_reader import ask_ui

        self.make()
        self.c.ask.start()
        self.assertTrue(wait_for(lambda: self.c.ask.ready is not None))
        planner = self.app.factory.planner
        with mock.patch.object(planner.engine, "prestart", object(), create=True), \
                mock.patch.object(planner, "read_ahead") as read:
            self.c.ask._read_ahead_at -= ask_ui.READ_AHEAD_EVERY_S + 1       # the last read has run out
            self.c.ask.note_listening()
            self.assertTrue(wait_for(lambda: read.call_count == 1))
            self.c.ask.note_listening()                                      # fresh now: nothing again
            settle()
            QTest.qWait(30)
            self.assertEqual(read.call_count, 1)

    def test_it_never_starts_while_a_request_runs_and_does_not_block_listening(self) -> None:
        self.make()
        self.c.ask.start()
        self.assertTrue(wait_for(lambda: self.c.ask.ready is not None))
        planner = self.app.factory.planner
        with mock.patch.object(planner, "read_ahead") as read:
            self.c.ask._running = SimpleNamespace(cancel_requested=False)
            self.c.ask.note_listening()
            settle()
            self.c.ask._running = None
        read.assert_not_called()

    def test_the_talk_keys_and_the_wake_words_microphone_both_come_through_it(self) -> None:
        self.make()
        calls: list[str] = []
        self.c.ask.note_listening = lambda: calls.append("listening")
        self.c._talk_before()
        self.assertEqual(calls, ["listening"])


class ReplyVoiceLogTests(AppTestCase):
    def test_one_line_says_how_long_the_answers_voice_took(self) -> None:
        self.make()
        spoken = SimpleNamespace(kind=KIND_REPLY)
        self.voice.current = lambda: spoken
        self.c._ask_t0 = 100.0                                               # the Ask started
        with mock.patch.object(ui.time, "monotonic", return_value=101.25):
            with self.assertLogs("briefing_reader.ui", level="INFO") as logs:
                self.c._on_voice_speaking("Right, sir.")
        lines = [line for line in logs.output if "reply voice started" in line]
        self.assertEqual(len(lines), 1)
        self.assertIn("Ask: reply voice started after 1.25 s (understood -> first audio)", lines[0])
        self.assertIsNone(self.c._ask_t0)
        self.assertNotIn("Right, sir", "\n".join(logs.output))
        with self.assertNoLogs("briefing_reader.ui", level="INFO"):          # once per Ask
            self.c._on_voice_speaking("Friday has your sync.")

    def test_an_acknowledgement_is_not_the_answer(self) -> None:
        self.make()
        self.voice.current = lambda: SimpleNamespace(kind=KIND_ACK)
        self.c._ask_t0 = ui.time.monotonic()
        with self.assertNoLogs("briefing_reader.ui", level="INFO"):
            self.c._on_voice_speaking("One moment, sir.")
        self.assertIsNotNone(self.c._ask_t0)                                 # the answer's own voice is still timed

    def test_an_ask_that_started_long_ago_is_not_timed(self) -> None:
        self.make()
        self.voice.current = lambda: SimpleNamespace(kind=KIND_REPLY)
        self.c._ask_t0 = ui.time.monotonic() - 300
        with self.assertNoLogs("briefing_reader.ui", level="INFO"):
            self.c._on_voice_speaking("Friday has your sync.")

    def test_an_ask_that_really_started_arms_it_and_a_cancelled_ask_clears_nothing_else(self) -> None:
        self.make()
        self.c._on_ask_started(1, "what's on Friday?")
        self.assertIsNotNone(self.c._ask_t0)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    unittest.main()
