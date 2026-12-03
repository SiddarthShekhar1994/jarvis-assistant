"""The live meeting helper, part 1: hearing the call as it goes (no Qt).

Owner decisions (2026-12-02, PLAN-meeting.md): speech runs on this PC (option B), live; the audio is not kept
unless the owner ticks "Also keep the audio" (then 7 days, as before); the transcript is kept 30 days.

How it hears. The recorder (meeting_audio.Recorder) hands each channel's new audio to ``LiveListener.feed`` every
tick (its ``tap``). A ``PieceCutter`` per channel cuts the audio into pieces: a piece opens on sound, and closes at
``QUIET_S`` (0.6 s) of quiet or at ``MOST_S`` (12 s); a piece with almost no sound is dropped. Each closed piece goes
to one warm speech process (talk_speech's worker and protocol: ``SpeechClient``, its own process, the live model,
``distil-large-v3`` by default, on the GPU when it can) and becomes a ``LiveLine`` (channel, speaker, start, end,
words). While a piece is still open, ``peek`` every ``PEEK_EVERY_S`` shows the words coming in (``on_partial``).

Echo. Without headphones the microphone also hears the call. A microphone piece whose words are mostly
(``ECHO_SHARE``) the words of a call-audio line within ``ECHO_WINDOW_S`` (3 s) of it is dropped. So that the call
audio's line is there to compare with, a microphone piece waits while the call audio has a piece open that began
before it ended (at most ECHO_WINDOW_S of audio), and call-audio pieces are written down first.

The transcript. ``transcript()`` is the same shape as the after-call pass's (meeting_speech.transcribe_meeting:
version, kind, speakers, durations, turns) plus ``"live": true``; it is written to ``transcript.json`` in the meeting's
folder as the call goes (at most every ``WRITE_EVERY_S``) and once more at ``finish()``. Nothing is written down
again after Stop unless the audio was kept (meeting_pipeline decides).

Logs ("Meeting live: ..."): ids, channels, seconds, word counts, lags, statuses and error codes only - never words.

Public API
==========
``Piece(channel, start, end, pcm, cut)``; ``PieceCutter(channel)``: ``feed(data) -> [Piece]``, ``flush() -> Piece |
None``, ``position``, ``open_start``, ``open_pcm()``.
``LiveLine(channel, speaker, start, end, text, ms, lag_ms)``.
``LiveListener(client, kind=, folder=, meeting_id=, clock=, on_line=, on_partial=, on_status=)``: ``feed(channel,
data)`` (the recorder's thread), ``pump() -> lines made`` (the worker's thread, or a test), ``run_thread()``,
``finish(timeout_s) -> transcript``, ``close()``, ``lines``, ``transcript()``, ``error``, ``echo_dropped``.
``words(text)``, ``echo_of(mic_text, call_texts)``; ``live_client(models_root, model, device)`` (the warm process's
client for the live model; it starts nothing until the first piece).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import meetings as mt
from .meeting_audio import BYTES_PER_SAMPLE, SAMPLE_RATE, SILENCE_PEAK, peak

logger = logging.getLogger(__name__)

FRAME_S = 0.1                     # the cutter looks at the audio in steps of this
FRAME_BYTES = int(FRAME_S * SAMPLE_RATE) * BYTES_PER_SAMPLE
QUIET_S = 0.6                     # a piece closes after this much quiet ...
MOST_S = 12.0                     # ... or at this length
PREROLL_S = 0.2                   # quiet kept before a piece's first sound (the start of a word)
MIN_SOUND_S = 0.2                 # a piece with less sound than this (a click, a knock) is dropped
PEEK_EVERY_S = 1.0                # an open piece's words are asked for this often
ECHO_WINDOW_S = 3.0               # a microphone piece is compared with call-audio lines this close to it
ECHO_SHARE = 0.6                  # ... and dropped when this share of its words are theirs
WRITE_EVERY_S = 5.0               # transcript.json is brought up to date at most this often
WAIT_S = 0.05                     # the worker looks for work this often
LIVE_MODEL = "distil-large-v3"    # owner decision: the talk key's model, on the GPU
LIVE_IDLE_S = 3 * 3600.0          # the warm process never goes idle during a call (the 3 hour cap)
FINISH_S = 20.0                   # finish() waits at most this long for the last pieces

ST_LISTENING = "listening"
ST_SPEECH_MISSING = "speech_missing"   # the add-on or the model is not there: nothing is written down
ST_FAILING = "failing"                 # pieces keep failing (the process can't start, say)

_STOP_ERRORS = ("addon_missing", "model_missing", "start_failed")
_WORD_RE = re.compile(r"[a-z0-9']+")


@dataclass(frozen=True)
class Piece:
    channel: str
    start: float                  # seconds into the call (the channel's audio)
    end: float                    # ... where its last sound ended
    pcm: bytes = field(repr=False)
    cut: str = "quiet"            # "quiet", "cap" (MOST_S) or "end" (the call ended)

    @property
    def seconds(self) -> float:
        return len(self.pcm) / (SAMPLE_RATE * BYTES_PER_SAMPLE)


class PieceCutter:
    """One channel's audio cut into pieces at QUIET_S of quiet or MOST_S (see the module docstring)."""

    def __init__(self, channel: str, *, quiet_s: float = QUIET_S, most_s: float = MOST_S,
                 preroll_s: float = PREROLL_S, min_sound_s: float = MIN_SOUND_S, loud: int = SILENCE_PEAK) -> None:
        self.channel = channel
        self._quiet_frames = max(1, round(quiet_s / FRAME_S))
        self._most_frames = max(1, round(most_s / FRAME_S))
        self._preroll = deque(maxlen=max(0, round(preroll_s / FRAME_S)))
        self._min_sound = max(1, round(min_sound_s / FRAME_S))
        self._loud = loud
        self._rest = b""
        self._frames_in = 0               # whole frames looked at so far
        self._open: list[bytes] = []
        self._open_first = 0              # the frame index the open piece starts at
        self._sound = 0                   # frames with sound in the open piece
        self._quiet_run = 0
        self._last_loud = 0               # the frame index after the open piece's last sound

    @property
    def position(self) -> float:
        """Seconds of this channel's audio looked at."""
        return self._frames_in * FRAME_S

    @property
    def open_start(self) -> float | None:
        """Where the open piece began (seconds), or None."""
        return self._open_first * FRAME_S if self._open else None

    def open_pcm(self) -> bytes:
        """The open piece's audio so far (for a peek), b"" when none has sound yet."""
        return b"".join(self._open) if self._open and self._sound else b""

    def feed(self, data: bytes) -> list[Piece]:
        pieces: list[Piece] = []
        data = self._rest + data
        whole = len(data) - len(data) % FRAME_BYTES
        self._rest = data[whole:]
        for offset in range(0, whole, FRAME_BYTES):
            piece = self._frame(data[offset:offset + FRAME_BYTES])
            if piece is not None:
                pieces.append(piece)
        return pieces

    def _frame(self, frame: bytes) -> Piece | None:
        index = self._frames_in
        self._frames_in += 1
        loud = peak(frame) >= self._loud
        if not self._open:
            if not loud:
                self._preroll.append(frame)
                return None
            self._open = list(self._preroll) + [frame]
            self._open_first = index - len(self._preroll)
            self._preroll.clear()
            self._sound, self._quiet_run, self._last_loud = 1, 0, index + 1
        else:
            self._open.append(frame)
            if loud:
                self._sound += 1
                self._quiet_run = 0
                self._last_loud = index + 1
            else:
                self._quiet_run += 1
        if self._quiet_run >= self._quiet_frames:
            return self._close("quiet")
        if len(self._open) >= self._most_frames:
            return self._close("cap")
        return None

    def _close(self, cut: str) -> Piece | None:
        frames, first, sound, last = self._open, self._open_first, self._sound, self._last_loud
        self._open, self._sound, self._quiet_run = [], 0, 0
        if sound < self._min_sound:
            return None
        return Piece(self.channel, round(first * FRAME_S, 2), round(last * FRAME_S, 2), b"".join(frames), cut)

    def flush(self) -> Piece | None:
        """The call ended: the open piece (its last partial frame included), if it has enough sound."""
        if self._rest and self._open:
            self._open.append(self._rest)
        self._rest = b""
        if not self._open:
            return None
        return self._close("end")


@dataclass(frozen=True)
class LiveLine:
    channel: str
    speaker: str                  # "You", "Others" or "Room"
    start: float
    end: float
    text: str = field(repr=False)
    ms: int = 0                   # the speech process's time for the piece
    lag_ms: int = 0               # the piece's close to its words

    def to_json(self) -> dict[str, Any]:
        return {"speaker": self.speaker, "start": self.start, "end": self.end, "text": self.text}


def words(text: str) -> list[str]:
    return _WORD_RE.findall(str(text or "").casefold())


def echo_of(mic_text: str, call_texts: Iterable[str], share: float = ECHO_SHARE) -> bool:
    """The microphone's words are (mostly) words the call audio said: an echo of the speakers."""
    mine = words(mic_text)
    if not mine:
        return False
    theirs: set[str] = set()
    for text in call_texts:
        theirs.update(words(text))
    if not theirs:
        return False
    found = sum(1 for word in mine if word in theirs)
    if len(mine) <= 2:
        return found == len(mine)
    return found / len(mine) >= share


def live_client(models_root: Path, model: str = LIVE_MODEL, device: str = "auto") -> Any:
    """The live speech process's client (talk_speech.SpeechClient) for ``model`` under ``models_root``. Making it
    starts no process; the first piece does."""
    from .meeting_speech import SPEECH_MODELS, model_dir
    from .talk_speech import SpeechClient

    entry = SPEECH_MODELS.get(model) or SPEECH_MODELS[LIVE_MODEL]
    return SpeechClient(model_dir(Path(models_root), entry), idle_s=LIVE_IDLE_S, device=device)


class LiveListener:
    """See the module docstring. ``feed`` is called on the recorder's thread and only cuts; the speech process is
    asked on the worker's thread (``run_thread``) or by ``pump`` in a test. Callbacks come on the worker's thread:
    ``on_line(LiveLine)``, ``on_partial(channel, words)``, ``on_status(state)``."""

    def __init__(self, client: Any, *, kind: str = mt.KIND_CALL, folder: Path | None = None, meeting_id: str = "",
                 clock: Callable[[], float] = time.monotonic,
                 on_line: Callable[[LiveLine], Any] | None = None,
                 on_partial: Callable[[str, str], Any] | None = None,
                 on_status: Callable[[str], Any] | None = None,
                 write_every_s: float = WRITE_EVERY_S, peek_every_s: float = PEEK_EVERY_S) -> None:
        self.client = client
        self.kind = mt.clean_kind(kind)
        self.folder = Path(folder) if folder is not None else None
        self.meeting_id = meeting_id
        self._clock = clock
        self._on_line, self._on_partial, self._on_status = on_line, on_partial, on_status
        self._write_every_s, self._peek_every_s = write_every_s, peek_every_s
        self.speakers = mt.speakers(self.kind)
        self._cutters = {channel: PieceCutter(channel) for channel in mt.channels(self.kind)}
        self._queues: dict[str, deque[tuple[Piece, float]]] = {channel: deque() for channel in self._cutters}
        self._lock = threading.Lock()
        self._work = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._finishing = False
        self._last_peek = {channel: 0.0 for channel in self._cutters}
        self._peeked = {channel: 0 for channel in self._cutters}     # the open piece's size at the last peek
        self._last_write = 0.0
        self._dirty = False
        self.lines: list[LiveLine] = []
        self.state = ST_LISTENING
        self.error = ""
        self.pieces = 0
        self.failed = 0
        self.echo_dropped = 0

    # ---- the recorder's side ------------------------------------------------------------------

    def feed(self, channel: str, data: bytes) -> None:
        cutter = self._cutters.get(channel)
        if cutter is None or not data:
            return
        with self._lock:
            pieces = cutter.feed(data)
            now = self._clock()
            for piece in pieces:
                self._queues[channel].append((piece, now))
        if pieces or cutter.open_pcm():
            self._work.set()

    # ---- the worker's side --------------------------------------------------------------------

    def _next(self) -> tuple[Piece, float] | None:
        """The next piece to write down: the call audio's first (an echo's original), then the microphone's - held
        while the call audio has a piece open that began before it ended (up to ECHO_WINDOW_S of audio)."""
        with self._lock:
            loop = self._queues.get(mt.LOOPBACK)
            if loop:
                return loop.popleft()
            mic = self._queues.get(mt.MIC)
            if not mic:
                return None
            piece = mic[0][0]
            other = self._cutters.get(mt.LOOPBACK)
            if (other is not None and not self._finishing and other.open_start is not None
                    and other.open_start <= piece.end and other.position < piece.end + ECHO_WINDOW_S):
                return None
            return mic.popleft()

    def pump(self) -> int:
        """Writes down every piece that is ready (then peeks at open ones); the number of lines made."""
        made = 0
        while True:
            item = self._next()
            if item is None:
                break
            if self._write_down(*item):
                made += 1
        if not made and not self._finishing:
            self._peek()
        if self._dirty and (self._finishing or self._clock() - self._last_write >= self._write_every_s):
            self.write()
        return made

    def _set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            logger.info("Meeting live %s: speech %s", self.meeting_id, state)
            if self._on_status is not None:
                self._on_status(state)

    def _write_down(self, piece: Piece, closed_at: float) -> bool:
        self.pieces += 1
        if self.state == ST_SPEECH_MISSING:
            return False                                       # no add-on or model: the pieces are let go
        heard = self.client.understand(piece.pcm)
        lag_ms = int(max(0.0, self._clock() - closed_at) * 1000)
        if not heard.ok:
            self.failed += 1
            self.error = str(heard.error or "failed")
            logger.info("Meeting live %s: piece %s %.1f s failed (%s)", self.meeting_id, piece.channel, piece.seconds,
                        self.error)
            if self.error in _STOP_ERRORS:
                self._set_state(ST_SPEECH_MISSING)
            elif self.failed >= 3 and self.failed * 2 > self.pieces:
                self._set_state(ST_FAILING)
            return False
        if self.state == ST_FAILING:
            self._set_state(ST_LISTENING)
        text = " ".join(str(heard.text or "").split())
        count = len(words(text))
        if not count:
            logger.info("Meeting live %s: piece %s %.1f s, no words, lag %d ms", self.meeting_id, piece.channel,
                        piece.seconds, lag_ms)
            return False
        if piece.channel == mt.MIC and self.kind == mt.KIND_CALL:
            near = [line.text for line in self.lines if line.channel == mt.LOOPBACK
                    and line.start <= piece.end + ECHO_WINDOW_S and line.end >= piece.start - ECHO_WINDOW_S]
            if echo_of(text, near):
                self.echo_dropped += 1
                logger.info("Meeting live %s: piece mic %.1f s dropped as an echo (%d words)", self.meeting_id,
                            piece.seconds, count)
                return False
        line = LiveLine(piece.channel, self.speakers.get(piece.channel, mt.SPEAKERS[mt.MIC]), piece.start,
                        piece.end, text, ms=int(heard.ms or 0), lag_ms=lag_ms)
        with self._lock:
            self.lines.append(line)
            self._dirty = True
        self._peeked[piece.channel] = 0
        logger.info("Meeting live %s: piece %s %.1f s (%s), %d words, speech %d ms, lag %d ms", self.meeting_id,
                    piece.channel, piece.seconds, piece.cut, count, line.ms, lag_ms)
        if self._on_line is not None:
            self._on_line(line)
        return True

    def _peek(self) -> None:
        if self._on_partial is None or self.state == ST_SPEECH_MISSING:
            return
        now = self._clock()
        for channel, cutter in self._cutters.items():
            with self._lock:
                pcm = cutter.open_pcm()
            if not pcm or len(pcm) == self._peeked[channel] or now - self._last_peek[channel] < self._peek_every_s:
                continue
            self._last_peek[channel] = now
            self._peeked[channel] = len(pcm)
            text = self.client.peek(pcm)
            if text:
                self._on_partial(channel, " ".join(text.split()))

    # ---- the transcript -----------------------------------------------------------------------

    def transcript(self) -> dict[str, Any]:
        from .meeting_speech import TURN_CHARS, Segment, merge_turns

        with self._lock:
            lines = list(self.lines)
            durations = {channel: round(cutter.position, 1) for channel, cutter in self._cutters.items()}
        mic = [Segment(line.start, line.end, line.text) for line in lines if line.channel == mt.MIC]
        loop = [Segment(line.start, line.end, line.text) for line in lines if line.channel == mt.LOOPBACK]
        return {"version": 1, "kind": self.kind, "speakers": dict(self.speakers), "durations": durations,
                "turns": merge_turns(mic, loop, speakers=self.speakers, most=TURN_CHARS), "live": True,
                "lines": len(lines)}

    def write(self) -> dict[str, Any] | None:
        """``transcript.json`` brought up to date (in the meeting's folder; nothing without one)."""
        self._dirty = False
        self._last_write = self._clock()
        if self.folder is None:
            return None
        transcript = self.transcript()
        try:
            mt._write_json(self.folder / mt.TRANSCRIPT_FILE, transcript)
        except OSError as exc:
            logger.warning("Meeting live %s: the transcript could not be saved (%s)", self.meeting_id,
                           type(exc).__name__)
        return transcript

    # ---- running ------------------------------------------------------------------------------

    def run_thread(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="meeting-live", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while True:
            self._work.wait(WAIT_S)
            self._work.clear()
            stopping = self._stop.is_set()
            if stopping and not self._finishing:
                break                                          # close(): nothing more is written down
            try:
                self.pump()                                    # finish(): the last pieces are drained here
            except Exception as exc:  # noqa: BLE001 - the listener never takes the recording down
                logger.warning("Meeting live %s: the listener failed on a piece (%s)", self.meeting_id,
                               type(exc).__name__)
            if stopping:
                break

    def finish(self, timeout_s: float = FINISH_S) -> dict[str, Any]:
        """The call ended: the open pieces closed and written down (at most ``timeout_s``), the worker stopped and
        transcript.json written. Returns the transcript. The speech process stays (``close()`` ends it)."""
        began = self._clock()
        with self._lock:
            self._finishing = True
            for channel, cutter in self._cutters.items():
                piece = cutter.flush()
                if piece is not None:
                    self._queues[channel].append((piece, began))
        self._stop.set()
        self._work.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout_s)
        left = sum(len(queue) for queue in self._queues.values())
        if left and thread is None:
            self.pump()                                        # no worker (a test, a plain pump caller)
        self._dirty = True
        transcript = self.write() or self.transcript()
        logger.info("Meeting live %s: finished, %d lines from %d pieces (%d failed, %d echo dropped)",
                    self.meeting_id, len(self.lines), self.pieces, self.failed, self.echo_dropped)
        return transcript

    def close(self) -> None:
        self._stop.set()
        self._work.set()
        close = getattr(self.client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001 - the process is going away anyway
                pass
