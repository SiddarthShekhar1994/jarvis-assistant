"""Talking to Jarvis in the app (Qt): the talk key's toggle, what the owner sees and what was heard going in
(owner decisions 2026-11-09).

The app makes a :class:`TalkController` while [talk] and [ask] are on (AppController._create_talk); the talk key's
message ("talk": true) calls :meth:`TalkController.toggle`: listen when idle; while listening, end the talk now
(what was said goes in); while it is being understood, nothing. :meth:`cancel` (Esc, while listening) ends a talk
with nothing going in. Before the microphone opens, the add-ons and the speech model are checked: what is missing
is said on the bar with its fix, and nothing opens.

A talk: Jarvis comes forward in the mode he is in (``bring_forward``), stops talking and pauses a playing briefing
(``before_talk``); the microphone opens (talk.TalkSession: the one picked in Settings > Talk - the same setting as
Settings > Meetings' - else the Windows default); the orb listens (``set_look``) with the microphone's level
(``set_level``) and the bar says so (``show_status``). When it ends, the microphone closes at once; the audio
(memory only) goes to the warm speech process (talk_speech.SpeechClient) on a worker thread, and the words go in
through ``submit`` (AskController.submit_spoken: the same routes and gates as typed words, so cards still need a
click - voice approves nothing but the one narrow case below, and never undoes). Logs hold kinds, counts and times
only: never what was said.

A "yes" (less friction part D1, voice_approve.py): when the words heard only say yes, the clip they came from (memory
only, dropped at once) goes to ``yes_check(clip, done)`` - the app's voiceprint check - and ``done()`` hands the words in
once its verdict is known; without a ``yes_check`` the words go in at once. The verdict is the app's to keep for that one
submit; talk_ui never decides anything from it.

Live captions (smaller items part 9, owner decisions 2026-11-24): while the owner talks, the words heard so far
(talk.CaptionPump over SpeechClient.peek; [talk] live_captions "auto" / "on" / "off") show on the bar's status line -
the window's and the HUD's - in quotes, the newest CAPTION_WORDS, and through it as Home's caption's dim thinking line.
They go nowhere else: not to the second screen, LIVE, the conversation or the log, and never in. Each talk's end (what
was said going in, Esc, a cancel, the microphone stopping) clears them at once, and a partial that comes back after is
dropped. During a call they still show (they are on screen only). The same for a talk "Hey Jarvis" started, without the
wake words.

"Hey Jarvis" (wake_ui, owner decisions 2026-11-12) starts the same talk through :meth:`TalkController.listen_from_wake`
on the listener's audio instead of a microphone of its own: 5 s to start the request; a request said in the same
breath ("Hey Jarvis, open Spotify") keeps the audio from before the wake in its clip and loses the wake words from what
goes in; a soft chime when nothing was said CHIME_CHECK_MS after the wake (it never starts the request); a talk that
heard nothing ends quietly ("I didn't hear a request."), and ``wakeTalkEnded`` says how each one ended (counts only).

Settings > Talk (:class:`TalkSettingsPanel`, :meth:`TalkController.settings_rows`): the key, the model and whether
it is downloaded (Download, only on the owner's click: meeting_speech.ModelDownloader into its own folder), the
add-ons and the command that installs them (the owner runs it; Jarvis never runs pip). The key's row also says when
the hotkey agent - another process - last found it held by another program (hotkey.key_taken: the agent's status
file in the data folder, statuses only). Canvas part 5B: its Microphone row (``mic_row``: meetings_view.DeviceRow, the
same saved pick as Settings > Meetings' "Microphone (You)" - the app's ``mic_picker`` saves it -, the microphones heard
silent this session marked "(silent)"; never logged); nothing is picked for the owner.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

from . import hud, talk
from .hotkey import describe_combo, key_taken
from .meetings_view import MIC_NOTE, DeviceRow

# Settings > Talk's key row when the hotkey agent found the talk key held by another program.
KEY_TAKEN_TEXT = "{key} - another program has it; choose another [talk] key in config.toml"

logger = logging.getLogger(__name__)

IDLE, LISTENING, UNDERSTANDING = "idle", "listening", "understanding"
POLL_MS = 30
ADDONS = ("faster-whisper==1.2.1", "PyAudioWPatch==0.2.12.9")   # the laptop's meetings versions (pinned)

SETTINGS_KEY = "talk"
SETTINGS_TITLE = "Talk"
SETTINGS_NOTE = ("Tap the talk key, say what you want, and Jarvis takes it after about half a second of quiet: tap "
                 "again to end sooner, Esc to cancel. He hears you only from the tap to the end, and shows that he is "
                 "listening. Your speech becomes text on this PC and the sound is never saved; what he heard goes in as "
                 "if you had typed it, so cards still need your click.")
SETTINGS_HOW = ("Turn it on with JARVIS_TALK_ENABLED=true in .env, then restart the \"Briefing hotkey\" task. The key "
                "and the model are [talk] in config.toml; Change sets the quiet that ends a talk, how long the model "
                "stays loaded and live captions on this PC (used after a restart).")

NOT_CAUGHT = "I didn't catch that."
MUTED = "I heard nothing at all: is your microphone muted?"
MUTED_HUD = "I heard nothing, {sir}: check the microphone."


def muted_text(name: str = "", follows_default: bool = False) -> str:
    """What the bar says when the microphone gave nothing at all: it names the microphone (the owner's own screen),
    says when it is a virtual one, and where another is picked."""
    if not name:
        return MUTED
    where = "the Windows default" if follows_default else "picked in Settings > Talk"
    if talk.virtual_microphone(name):
        return (f"I heard nothing: \u201c{name}\u201d ({where}) is a virtual microphone, silent unless its app runs. "
                "Pick your real one in Settings > Talk > Microphone.")
    return (f"I heard nothing at all from \u201c{name}\u201d ({where}): is it muted?"
            + (" Another can be picked in Settings > Talk > Microphone." if follows_default else ""))
CANCELLED = "Cancelled."
LISTENING_TEXT = "Listening: tap {key} to end, Esc to cancel."   # (whole on the canvas's one status line)
CAPTION_FORMAT = "\u201c{words}\u201d"     # a live caption on the status line: the words heard so far, in quotes
WAKE_NOTHING = "I didn't hear a request."      # a talk "Hey Jarvis" started that heard nothing (a false wake, often)
# How a talk "Hey Jarvis" started ended (wakeTalkEnded): what was heard went in / nothing was heard / Esc or Stop /
# the microphone or the understanding failed.
WAKE_REQUEST, WAKE_HEARD_NOTHING, WAKE_CANCELLED, WAKE_STOPPED = "request", "nothing", "cancelled", "stopped"
DEVICE_STOPPED = "The microphone stopped; try again."
UNDERSTANDING_TEXT = "Understanding..."
NOT_UNDERSTOOD = "I couldn't make that out; try again."
MIC_TEXTS = {
    talk.ERR_NO_AUDIO_ADDON: "To talk to me, install the add-ons: Settings > Talk shows how.",
    talk.ERR_NO_MICROPHONE: "I can't find a microphone.",
    talk.ERR_MIC_BUSY: "Your microphone wouldn't open: another app may be using it, or Windows' privacy settings "
                       "block it.",
}


def pip_command(python: str | None = None) -> str:
    """The command that installs the add-ons, for the owner to run (python.exe, never pythonw.exe)."""
    path = Path(python or sys.executable)
    if path.name.lower() == "pythonw.exe":
        path = path.with_name("python.exe")
    text = str(path).replace("\\", "/")
    head = f'& "{text}"' if " " in text else text
    return f"{head} -m pip install {' '.join(ADDONS)}"


class TalkSettingsPanel(QWidget):
    """Settings > Talk's own part: the model's state with Download (only on a click) and the add-ons' command."""

    downloadClicked = Signal()

    def __init__(self, pip_line: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setFont(hud.body_font(13))
        hud.set_label_color(self.status, hud.TEXT_SOFT)
        self.download = QPushButton("Download the speech model")
        self.download.setCursor(Qt.CursorShape.PointingHandCursor)
        self.download.clicked.connect(self.downloadClicked)
        self.addons = QLabel("The add-ons (you install them; Jarvis never does):")
        self.addons.setFont(hud.body_font(13))
        hud.set_label_color(self.addons, hud.TEXT_SOFT)
        self.pip = QLabel(pip_line)
        self.pip.setWordWrap(True)
        self.pip.setFont(hud.mono_font(11))
        self.pip.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # Canvas part 5B: the microphone, first - the one setting Settings > Meetings' "Microphone (You)" also shows
        self.mic_row = DeviceRow("Microphone", note=MIC_NOTE)
        layout.addWidget(self.mic_row)
        for widget in (self.status, self.download, self.addons, self.pip):
            layout.addWidget(widget)

    def add_part(self, widget: QWidget) -> None:
        """Another part of Settings > Talk under this one ("Hey Jarvis": wake_ui.WakePanel)."""
        self.layout().addWidget(widget)

    def show_state(self, *, ready: bool, downloading: bool, percent: int, error: str, size_text: str,
                   addons_missing: bool) -> None:
        if ready:
            text = "The speech model is on this PC."
        elif downloading:
            text = f"Downloading the speech model ({size_text}) from Hugging Face: {percent}%."
        elif error:
            text = f"The download stopped ({error}). Click Download to try again; it carries on where it stopped."
        else:
            text = f"The speech model ({size_text}) is downloaded only when you click Download."
        self.status.setText(text)
        self.download.setVisible(not ready)
        self.download.setEnabled(not downloading)
        self.download.setText(f"Downloading... {percent}%" if downloading else "Download the speech model")
        self.addons.setVisible(addons_missing)
        self.pip.setVisible(addons_missing)


class TalkController(QObject):
    """See the module docstring. ``threaded`` False (tests): understanding and downloads run in the caller."""

    stateChanged = Signal(str)
    wakeTalkEnded = Signal(str)     # a talk "Hey Jarvis" started ended: WAKE_REQUEST, WAKE_HEARD_NOTHING, ...
    _heard = Signal(object, int)
    _partial = Signal(int, str)     # a live caption's words, from the pump's worker thread (never logged)
    _download_progress = Signal(int, int)
    _downloaded = Signal(str)
    _global_esc = Signal()          # the global Esc (desktop.stopkeys) fires on its own thread

    def __init__(self, config: Any, *, bring_forward: Callable[[], Any], before_talk: Callable[[], Any],
                 show_status: Callable[..., Any], submit: Callable[[str], Any],
                 set_look: Callable[[str], Any] | None = None, set_level: Callable[[float | None], Any] | None = None,
                 parent: QObject | None = None, models_root: Path | None = None,
                 picked_mic: Callable[[], str] | None = None, backend_loader: Callable[[], tuple[Any, str]] | None = None,
                 client_factory: Callable[[Path, str, float], Any] | None = None,
                 audio_missing: Callable[[], str] | None = None, speech_missing: Callable[[], str] | None = None,
                 downloader_factory: Callable[..., Any] | None = None, threaded: bool = True,
                 clock: Callable[[], float] = time.monotonic, stopkeys: Any = None,
                 chime: Callable[[], Any] | None = None,
                 caption_start: Callable[[Callable[[], Any]], Any] | None = None) -> None:
        super().__init__(parent)
        from . import meeting_audio, meeting_speech, meetings

        self._cfg = config.talk
        self._data_dir = getattr(config, "data_dir", None)   # where the hotkey agent keeps its key status
        self._model = meeting_speech.SPEECH_MODELS[self._cfg.model]
        self._models_root = Path(models_root) if models_root is not None else meetings.models_root(config)
        self._folder = meeting_speech.model_dir(self._models_root, self._model)
        self._model_ready = lambda: meeting_speech.model_ready(self._folder, self._model)
        self._bring_forward, self._before_talk, self._show_status, self._submit = (bring_forward, before_talk,
                                                                                    show_status, submit)
        self._set_look = set_look or (lambda _state: None)
        self._set_level = set_level or (lambda _level: None)
        self._picked_mic = picked_mic or (lambda: meetings.DevicePrefs(meetings.meetings_root(config)).microphone)
        self._backend_loader = backend_loader or meeting_audio.load_backend
        self._client_factory = client_factory or self._new_client
        self._audio_missing = audio_missing or meeting_audio.backend_missing
        self._speech_missing = speech_missing or meeting_speech.speech_missing
        self._downloader_factory = downloader_factory or (
            lambda root, model, progress, cancel: meeting_speech.ModelDownloader.for_model(
                root, model, progress=progress, cancel=cancel))
        self._threaded = threaded
        self._clock = clock
        self._key = describe_combo(self._cfg.key) if self._cfg.key else "the talk key"
        self._last_mic: tuple[str, bool] | None = None        # the microphone the last talk opened (name, the default)
        # The window brief: the last talk ended with nothing at all from the microphone (its level stayed at zero) -
        # (its name, the microphone picked in Settings > Meetings then); None once a talk hears something.
        self._unheard: tuple[str, str] | None = None
        self._address = str(getattr(getattr(config, "assistant", None), "address", "sir"))
        self._state = IDLE
        self._session: talk.TalkSession | None = None
        self._backend: Any = None
        self._client: Any = None
        self._logged_why = ""                 # the speech process's CPU-fallback reason last logged (talk GPU fix)
        self._began = 0.0
        self._watching_escape = False
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)
        self._heard.connect(self._on_heard, Qt.ConnectionType.QueuedConnection)
        self._partial.connect(self._on_partial, Qt.ConnectionType.QueuedConnection)
        self._pump: talk.CaptionPump | None = None     # the talk under way's live captions (None: off for it)
        # How a partial is asked for (tests: in place, or later): a daemon thread when threaded, else in place.
        self._caption_start = caption_start if caption_start is not None else (
            None if threaded else (lambda work: work()))
        self._download_progress.connect(self._on_download_progress, Qt.ConnectionType.QueuedConnection)
        self._downloaded.connect(self._on_downloaded, Qt.ConnectionType.QueuedConnection)
        self._downloading = False
        self._download_percent = 0
        self._download_error = ""
        self._download_cancel = threading.Event()
        self._panel: TalkSettingsPanel | None = None
        self._refresh_settings: Callable[[], Any] = lambda: None
        self._closing = False
        if stopkeys is None:
            from .desktop.stopkeys import default_stopkeys

            stopkeys = default_stopkeys()      # a no-op under the test guard and off Windows
        self._stopkeys = stopkeys
        self._esc_armed = False
        self._global_esc.connect(self.cancel, Qt.ConnectionType.QueuedConnection)
        self._chime = chime or (lambda: None)       # "Hey Jarvis": the soft sound as he starts listening (wake_ui)
        self.extra_rows: Callable[[], list[tuple[str, str]]] | None = None    # Settings > Talk's "Hey Jarvis" rows
        # Part D1: the app's voiceprint check of a "yes" (``yes_check(clip, done)``; ``done()`` once, on the Qt thread).
        self.yes_check: Callable[[bytes, Callable[[], Any]], Any] | None = None
        self._heard_clip = b""                      # the clip being understood (memory only; dropped when it is heard)
        # Canvas part 5B: Settings > Talk's Microphone row - the app saves a pick (``mic_picker``; else the saved pick
        # is written here) and says which microphones were heard silent this session (``silent_mics``)
        self.mic_picker: Callable[[str], Any] | None = None
        self.silent_mics: Callable[[], Any] = lambda: ()
        self._prefs_root = lambda: meetings.meetings_root(config)
        self._wake_talk = False                     # the talk under way (or being understood) "Hey Jarvis" started
        self._chime_timer = QTimer(self)
        self._chime_timer.setSingleShot(True)
        self._chime_timer.setInterval(talk.CHIME_CHECK_MS)
        self._chime_timer.timeout.connect(self._maybe_chime)

    # ---- state ----------------------------------------------------------------------------------------------

    @property
    def state(self) -> str:
        return self._state

    def _set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self._set_look(state)
            self.stateChanged.emit(state)

    def _show(self, text: str, tone: str, hud_text: str | None = None) -> None:
        if not self._closing:
            self._show_status(text, tone, hud_text=hud_text)

    def missing(self) -> list[str]:
        """What a talk needs that is not here: "audio_addon", "speech_addon", "model" (in that order)."""
        pieces = []
        if self._audio_missing():
            pieces.append("audio_addon")
        if self._speech_missing():
            pieces.append("speech_addon")
        if not self._model_ready():
            pieces.append("model")
        return pieces

    def _missing_text(self, missing: list[str]) -> str:
        if "audio_addon" in missing or "speech_addon" in missing:
            return "To talk to me, install the add-ons faster-whisper and PyAudioWPatch: Settings > Talk shows how."
        return f"To talk to me, download the speech model ({self._model.size_text}) in Settings > Talk."

    def unheard(self) -> str | None:
        """The window brief: the last talk ended with nothing at all from the microphone (a muted one, or a virtual one
        that gives only silence) and no microphone was picked since: its name ("" unknown) for the canvas's "Jarvis
        can't hear you" (on screen only, never logged). None: the last talk heard something, or a microphone was picked
        in Settings > Meetings since."""
        unheard = self._unheard
        if unheard is None:
            return None
        name, picked = unheard
        return name if self._picked() == picked else None

    def wake_listening(self) -> bool:
        """Canvas part 5B: a talk "Hey Jarvis" started listens to the owner now (HEY JARVIS reads "Hearing you")."""
        return self._state == LISTENING and self._wake_talk

    def clear_unheard(self, name: str | None = None) -> bool:
        """The last talk's "can't hear you" no longer holds (the resilience review's L2): "Hey Jarvis"'s listener hears
        on that microphone now, or it is gone. ``name`` None: whatever it was. True when it was cleared."""
        if self._unheard is None or (name is not None and self._unheard[0] != str(name)):
            return False
        self._unheard = None
        return True

    def _picked(self) -> str:
        try:
            return str(self._picked_mic() or "")
        except Exception:  # noqa: BLE001 - unknown: the Windows default
            return ""

    # ---- a talk ---------------------------------------------------------------------------------------------

    def toggle(self) -> None:
        if self._state == LISTENING:
            self._finish(talk.END_OWNER)
            return
        if self._state == UNDERSTANDING:
            logger.info("Talk: the talk key while understanding; nothing")
            return
        self._listen()

    def cancel(self) -> bool:
        """Esc while listening (anywhere: a global Esc is held while the microphone is open, as during a desktop
        batch; or the window losing its view of the talk): the talk ends with nothing going in. True when there
        was one."""
        if self._state != LISTENING:
            return False
        self._finish(talk.END_CANCEL)
        return True

    def _listen(self) -> None:
        self._bring_forward()
        missing = self.missing()
        if missing:
            logger.info("Talk: not ready (%s)", ", ".join(missing))
            self._show(self._missing_text(missing), hud.TONE_WARN)
            return
        self._before_talk()
        backend, _missing = self._backend_loader()
        try:
            session = talk.TalkSession.start(backend, self._picked_mic(), quiet_ms=self._cfg.quiet_ms,
                                             clock=self._clock)
        except talk.TalkError as exc:
            self._close_backend(backend)
            logger.info("Talk: the microphone did not open (%s)", exc.code)
            self._show(MIC_TEXTS.get(exc.code, MIC_TEXTS[talk.ERR_MIC_BUSY]), hud.TONE_WARN)
            return
        self._begin(session, backend)

    def listen_from_wake(self, stream: Any, *, preroll: bytes = b"", device_name: str = "",
                         follows_default: bool = False, speaking: bool = False) -> bool:
        """"Hey Jarvis" was heard (wake_ui): a talk on the listener's audio. ``stream`` gives what came after the wake
        (``read_available``; its ``close`` ends the hand-off) and ``preroll`` what came before it; ``speaking``: the owner
        was still talking at the wake (no chime then). It goes as a tap of the talk key does (see the module docstring
        for what differs). False when no talk started - one is under way, or something it needs is missing - and the
        caller ends the hand-off; True once the talk owns ``stream``."""
        if self._state != IDLE or self._closing:
            return False
        self._bring_forward()
        missing = self.missing()
        if missing:
            logger.info("Talk: \"Hey Jarvis\", but not ready (%s)", ", ".join(missing))
            self._show(self._missing_text(missing), hud.TONE_WARN)
            return False
        self._before_talk()
        session = talk.TalkSession(stream, quiet_ms=self._cfg.quiet_ms, clock=self._clock, device_name=device_name,
                                   follows_default=follows_default, preroll=preroll,
                                   no_speech_s=talk.WAKE_NO_SPEECH_S, deaf_ms=talk.WAKE_START_DEAF_MS)
        self._wake_talk = True
        self._begin(session, None)
        if self._session is session and not speaking:
            self._chime_timer.start()
        return True

    def _begin(self, session: talk.TalkSession, backend: Any) -> None:
        """A talk's microphone is open (``backend``: its device library, None for the listener's audio): listen."""
        self._backend, self._session = backend, session
        self._began = self._clock()
        try:
            self._set_state(LISTENING)
            # part 5B (the walk's 8): words short enough for the canvas's one status line, never cut mid-sentence
            self._show(LISTENING_TEXT.format(key=self._key), hud.TONE_WORKING, hud_text="Listening...")
            self._watch_escape(True)
            self._esc_armed = bool(self._stopkeys.arm(self._global_esc.emit))
            self._timer.start()
        except Exception as exc:  # noqa: BLE001 - the microphone never stays open behind a failure
            logger.warning("Talk: starting to listen failed (%s)", type(exc).__name__)
            self._finish(talk.END_DEVICE)
            return
        try:
            self._pump = self._new_pump()
        except Exception as exc:  # noqa: BLE001 - no captions this talk; the talk goes on
            self._pump = None
            logger.info("Talk: no live captions this talk (%s)", type(exc).__name__)
        logger.info("Talk: listening%s (global Esc %s)", " after \"Hey Jarvis\"" if self._wake_talk else "",
                    "held" if self._esc_armed else "not held")

    def _maybe_chime(self) -> None:
        """CHIME_CHECK_MS into a talk "Hey Jarvis" started: nothing said yet - the chime, which the talk never takes for
        the request starting (the audio is kept all the same)."""
        session = self._session
        if session is None or self._state != LISTENING or not self._wake_talk:
            return
        if session.endpointer.heard_speech or session.speech_since(talk.WAKE_START_DEAF_MS):
            return                                  # already speaking: no chime over the request
        session.endpointer.deafen(talk.CHIME_DEAF_MS)
        try:
            self._chime()
        except Exception as exc:  # noqa: BLE001 - the window still shows that he listens
            logger.info("Talk: the chime did not play (%s)", type(exc).__name__)

    def _poll(self) -> None:
        session = self._session
        if session is None:
            self._timer.stop()
            return
        try:
            reason = session.poll()
            self._set_level(session.level)
        except Exception as exc:  # noqa: BLE001 - a failing read closes the microphone, never repeats
            logger.warning("Talk: reading the microphone failed (%s)", type(exc).__name__)
            reason = talk.END_DEVICE
        if reason:
            self._finish(reason)
            return
        pump = self._pump
        if pump is not None:
            try:
                pump.tick(session)
            except Exception as exc:  # noqa: BLE001 - captions never end a talk
                logger.info("Talk: live captions stopped (%s)", type(exc).__name__)
                self._pump = None
                pump.stop()

    # ---- live captions (smaller items part 9) ---------------------------------------------------------------

    def _captions_setting(self) -> str:
        setting = str(getattr(self._cfg, "live_captions", talk.CAPTIONS_AUTO) or talk.CAPTIONS_AUTO)
        return setting if setting in (talk.CAPTIONS_AUTO, talk.CAPTIONS_ON, talk.CAPTIONS_OFF) else talk.CAPTIONS_AUTO

    def _new_pump(self) -> talk.CaptionPump | None:
        """The talk's live captions, unless [talk] live_captions is "off" (or the client cannot peek). "auto" is asked
        again at every partial: the device the speech process last reported (GPU: on; the CPU, or not said yet: off).
        Making the client starts no process, and a partial never starts one."""
        setting = self._captions_setting()
        if setting == talk.CAPTIONS_OFF:
            return None
        client = self._ensure_client()
        peek = getattr(client, "peek", None)
        if not callable(peek):
            return None

        def wanted() -> bool:
            return talk.captions_on(setting, str(getattr(client, "device", "") or ""))

        deliver = self._partial.emit if self._threaded else self._on_partial
        return talk.CaptionPump(peek, deliver, wanted=wanted, clock=self._clock, start=self._caption_start)

    def _on_partial(self, generation: int, text: str) -> None:
        """A partial came back (on the GUI thread): its newest words on the status line - shown, never said, never
        logged, never in - unless the talk ended meanwhile."""
        pump = self._pump
        if pump is None or self._state != LISTENING or self._closing:
            return
        if self._wake_talk:
            from .wake import strip_wake_words

            text = strip_wake_words(text)       # "Hey Jarvis, open..." -> "Open..."
        words = pump.take(generation, text)
        if words:
            line = CAPTION_FORMAT.format(words=words)
            self._show(line, hud.TONE_WORKING, hud_text=line)

    def _stop_captions(self) -> None:
        pump, self._pump = self._pump, None
        if pump is not None:
            pump.stop()

    def _finish(self, reason: str) -> None:
        session, self._session = self._session, None
        self._stop_captions()                   # a partial still in flight is dropped; the line below replaces one shown
        self._timer.stop()
        self._chime_timer.stop()
        self._watch_escape(False)
        if self._esc_armed:
            self._esc_armed = False
            try:
                self._stopkeys.disarm()
            except Exception as exc:  # noqa: BLE001 - Esc goes back to the other programs either way
                logger.warning("Talk: releasing Esc failed (%s)", type(exc).__name__)
        try:
            self._set_level(None)
        except Exception:  # noqa: BLE001 - the look comes back with the state below
            pass
        if session is None:
            return
        if not session.ended:
            session.end(reason)
        backend, self._backend = self._backend, None
        self._close_backend(backend)
        clip, ended, muted = session.clip(), session.ended, session.muted
        device, follows = str(getattr(session, "device_name", "") or ""), bool(getattr(session, "follows_default", False))
        if device:
            self._last_mic = (device, follows)
        speech_ms = session.endpointer.speech_frames * talk.FRAME_MS
        if ended not in (talk.END_CANCEL, talk.END_DEVICE):
            self._unheard = (device, self._picked()) if muted else None    # (the canvas's "can't hear you")
        session.forget()
        logger.info("Talk: ended (%s) after %d ms, %d ms of speech%s%s", ended,
                    int((self._clock() - self._began) * 1000), speech_ms,
                    " (a virtual microphone)" if device and talk.virtual_microphone(device) else "",
                    " (after \"Hey Jarvis\")" if self._wake_talk else "")
        if not clip:
            self._set_state(IDLE)
            wake_talk, self._wake_talk = self._wake_talk, False
            outcome = WAKE_HEARD_NOTHING
            if ended == talk.END_CANCEL:
                outcome = WAKE_CANCELLED
                self._show(CANCELLED, hud.TONE_IDLE)
            elif ended == talk.END_DEVICE:
                outcome = WAKE_STOPPED
                self._show(DEVICE_STOPPED, hud.TONE_WARN)
            elif muted:
                from .persona import with_address

                self._show(muted_text(device, follows), hud.TONE_WARN,
                           hud_text=with_address(MUTED_HUD, getattr(self, "_address", "sir")))
            elif wake_talk:
                self._show(WAKE_NOTHING, hud.TONE_IDLE)      # a false wake, often: said quietly
            else:
                self._show(NOT_CAUGHT, hud.TONE_WARN)
            if wake_talk:
                self.wakeTalkEnded.emit(outcome)
            return
        self._set_state(UNDERSTANDING)
        self._show(UNDERSTANDING_TEXT, hud.TONE_WORKING, hud_text="One moment...")
        self._understand(clip)

    def _new_client(self, folder: Path, hints: str, idle_s: float) -> Any:
        from .talk_speech import SpeechClient

        return SpeechClient(folder, hints=hints, idle_s=idle_s, device=getattr(self._cfg, "device", "auto"))

    def _ensure_client(self) -> Any:
        """The speech process's client (made once; making it starts no process). With [talk] warm_at_open it keeps
        the model while Jarvis is open, else for keep_warm_minutes after a talk."""
        if self._client is None:
            from .talk_speech import KEEP_WHILE_OPEN_S

            idle_s = KEEP_WHILE_OPEN_S if self._warm_at_open() else float(self._cfg.keep_warm_minutes * 60)
            self._client = self._client_factory(self._folder, talk.hint_prompt(self._cfg.hints), idle_s)
        return self._client

    def _warm_at_open(self) -> bool:
        return bool(getattr(self._cfg, "warm_at_open", False))

    def warm_up(self) -> None:
        """Quick fixes 2026-12-06: loads the speech model in the background as Jarvis opens (the first talk waited
        72-82 s for it), on a worker thread: the window and the talk key never wait for it, and a talk that comes
        meanwhile waits only for this same load. Nothing happens with [talk] warm_at_open off, while closing, or when
        a talk could not run anyway (an add-on or the model missing). Logs only how long it took and where it runs."""
        if self._closing or not self._warm_at_open():
            return
        if self._speech_missing() or not self._model_ready():
            logger.info("Talk: the speech model is not warmed at open (%s)",
                        "add-on missing" if self._speech_missing() else "model not downloaded")
            return
        client = self._ensure_client()
        warm = getattr(client, "warm", None)
        if warm is None:
            return

        def work() -> None:
            began = time.monotonic()
            try:
                error, load_ms = warm()
            except Exception as exc:  # noqa: BLE001 - a failed warm-up leaves the first talk to load it, as before
                logger.warning("Talk: warming the speech model failed (%s)", type(exc).__name__)
                return
            took = int((time.monotonic() - began) * 1000)
            why = str(getattr(client, "fallback_reason", "") or "")
            if error:
                logger.warning("Talk: warming the speech model failed (%s) after %d ms%s", error, took,
                               f"; {why}" if why else "")
            else:
                device = str(getattr(client, "device", "") or "?")
                logger.info("Talk: speech model warm at open in %d ms (model load %d ms, %s%s)", took, load_ms,
                            device, f"; why: {why}" if why and device != "cuda" else "")
            self._logged_why = why

        if self._threaded:
            threading.Thread(target=work, name="talk-warm", daemon=True).start()
        else:
            work()

    def _understand(self, clip: bytes) -> None:
        client = self._ensure_client()
        self._heard_clip = bytes(clip) if self.yes_check is not None else b""

        def work() -> None:
            from .talk_speech import ERR_FAILED, Heard

            began = time.monotonic()
            try:
                heard = client.understand(clip)
            except Exception as exc:  # noqa: BLE001 - the talk key never stays dead behind a failure
                logger.warning("Talk: understanding failed (%s)", type(exc).__name__)
                heard = Heard(False, error=ERR_FAILED)
            took = int((time.monotonic() - began) * 1000)
            if self._threaded:
                self._heard.emit(heard, took)
            else:
                self._on_heard(heard, took)

        if self._threaded:
            threading.Thread(target=work, name="talk-understand", daemon=True).start()
        else:
            work()

    def _on_heard(self, heard: Any, took_ms: int) -> None:
        clip, self._heard_clip = self._heard_clip, b""      # the audio never outlives this call
        if self._state != UNDERSTANDING:
            return                                  # shut down meanwhile
        self._set_state(IDLE)
        wake_talk, self._wake_talk = self._wake_talk, False
        text = str(getattr(heard, "text", "") or "").strip()
        logger.info("Talk: understood in %d ms (model load %d ms): %s, %d characters", took_ms,
                    int(getattr(heard, "load_ms", 0) or 0), "ok" if heard.ok else heard.error, len(text))
        why = str(getattr(self._client, "fallback_reason", "") or "")
        if why and why != self._logged_why:              # a new CPU fallback since the warm-up (or the last talk)
            logger.info("Talk: speech runs on the CPU; why: %s", why)
        self._logged_why = why
        if not heard.ok:
            from . import talk_speech

            if heard.error in (talk_speech.ERR_ADDON, talk_speech.ERR_MODEL):
                self._show(self._missing_text(["speech_addon" if heard.error == talk_speech.ERR_ADDON else "model"]),
                           hud.TONE_WARN)
            else:
                self._show(NOT_UNDERSTOOD, hud.TONE_WARN)
            if wake_talk:
                self.wakeTalkEnded.emit(WAKE_STOPPED)
            return
        if wake_talk:
            from .wake import strip_wake_words

            text = strip_wake_words(text) if text else ""     # "Hey Jarvis, open Spotify." -> "Open Spotify."
            if not text:
                self._show(WAKE_NOTHING, hud.TONE_IDLE)        # a false wake, often: said quietly
                self.wakeTalkEnded.emit(WAKE_HEARD_NOTHING)
                return
        if not text:
            self._show(NOT_CAUGHT, hud.TONE_WARN)
            return
        self._hand_in(text, clip, wake_talk)

    def _hand_in(self, text: str, clip: bytes, wake_talk: bool) -> None:
        """What was heard goes in (once). Words that only say yes wait for the app's voiceprint check of their clip first
        (``yes_check``); a check that fails lets them in with no match, which approves nothing."""
        from .voice_approve import is_yes

        handed = False

        def go() -> None:
            nonlocal handed
            if handed:
                return
            handed = True
            self._submit(text)
            if wake_talk:
                self.wakeTalkEnded.emit(WAKE_REQUEST)

        check = self.yes_check
        if check is None or not clip or not is_yes(text):
            go()
            return
        try:
            check(clip, go)
        except Exception as exc:  # noqa: BLE001 - the words still go in; the app then has no verdict, so nothing is approved
            logger.warning("Talk: the voiceprint check of a yes failed (%s)", type(exc).__name__)
            go()

    def _close_backend(self, backend: Any) -> None:
        close = getattr(backend, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001 - a device library that is already gone
                pass

    # ---- Esc ------------------------------------------------------------------------------------------------

    def _watch_escape(self, on: bool) -> None:
        app = QApplication.instance()
        if app is None or on == self._watching_escape:
            return
        if on:
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
        self._watching_escape = on

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt's name
        if (event.type() == QEvent.Type.KeyPress and getattr(event, "key", lambda: None)() == Qt.Key.Key_Escape
                and self._state == LISTENING):
            self.cancel()
            return True
        return False

    # ---- Settings > Talk ------------------------------------------------------------------------------------

    def attach_panel(self, panel: TalkSettingsPanel, refresh: Callable[[], Any] | None = None) -> None:
        self._panel = panel
        self._refresh_settings = refresh or (lambda: None)
        panel.downloadClicked.connect(self.download)
        panel.mic_row.picked.connect(self.pick_microphone)
        self._show_panel()

    # ---- canvas part 5B: Settings > Talk's Microphone row ----------------------------------------------------------

    @property
    def mic_row(self) -> Any:
        return self._panel.mic_row if self._panel is not None else None

    def refresh_mic_row(self) -> None:
        """The row as it is now: the saved pick, the Windows default's name and the microphones connected (listed, never
        opened), those heard silent this session marked. A "can't hear you" whose microphone is gone is cleared."""
        row = self.mic_row
        if row is None:
            return
        default, choices = "", []
        backend = None
        try:
            backend, _missing = self._backend_loader()
            if backend is not None:
                choices = [str(getattr(device, "name", "") or "") for device in backend.inputs()]
                default = str(getattr(backend.default_input(), "name", "") or "")
        except Exception as exc:  # noqa: BLE001 - shown as none found
            logger.info("Talk: the microphones could not be listed (%s)", type(exc).__name__)
        finally:
            self._close_backend(backend)
        if choices and self._unheard is not None and self._unheard[0] and self._unheard[0] not in choices:
            self.clear_unheard()                      # its microphone is gone: nothing to say about it now
        row.set_state(self._picked(), default, [name for name in choices if name], silent=self.silent_names())

    def silent_names(self) -> list[str]:
        """The microphones heard silent this session: the last talk's (nothing at all from it) and the listener's."""
        names: list[str] = []
        if self._unheard is not None and self._unheard[0]:
            names.append(self._unheard[0])
        try:
            names += [str(name) for name in self.silent_mics() if name]
        except Exception:  # noqa: BLE001 - unknown: none more
            pass
        return names

    def pick_microphone(self, name: str) -> None:
        """The owner picked a microphone in the row ("" follows the Windows default): the app saves it - the same
        setting Settings > Meetings shows -, then the row shows it."""
        name = str(name or "")
        if self.mic_picker is not None:
            self.mic_picker(name)
        else:
            from . import meetings

            meetings.DevicePrefs(self._prefs_root()).set(microphone=name)
        logger.info("Talk: a microphone was picked in Settings > Talk")
        self.refresh_mic_row()

    def settings_rows(self) -> list[tuple[str, str]]:
        missing = [name for name in (self._audio_missing(), self._speech_missing()) if name]
        ready = self._model_ready()
        model = f"{self._model.name} ({self._model.size_text}): " + (
            "on this PC" if ready else f"downloading, {self._download_percent}%" if self._downloading
            else "not downloaded yet")
        key = self._key if self._cfg.key else "None"
        if self._cfg.key and key_taken(self._data_dir, "talk", self._cfg.key) is not None:
            key = KEY_TAKEN_TEXT.format(key=self._key)
        from . import gpu, settings_edit

        reported = str(getattr(self._client, "device", "") or "") if self._client is not None else ""
        runs_on = gpu.runs_on_text(gpu.status(getattr(self._cfg, "device", gpu.DEVICE_AUTO)), reported,
                                   setting="[talk] device")
        rows = [("Talk key", key),
                ("Speech model", model),
                ("Runs on", runs_on),
                ("Add-ons", "installed" if not missing else "missing: " + ", ".join(missing)),
                ("Last talk used", self._microphone_row()),
                ("Quiet that ends a talk", f"{self._cfg.quiet_ms} ms"),
                # warm_at_open: the minutes don't apply, so that row (and its Change button) gives way to this one
                ("Model loaded", "as Jarvis opens, kept while he is open") if self._warm_at_open()
                else ("Model kept loaded", f"{self._cfg.keep_warm_minutes} min after a talk"),
                ("Live captions", settings_edit.value_words("talk.live_captions", self._captions_setting()))]
        if self.extra_rows is not None:
            try:
                rows += list(self.extra_rows())
            except Exception as exc:  # noqa: BLE001 - Settings shows the talk's own rows whatever happens
                logger.warning("Talk: the \"Hey Jarvis\" rows failed (%s)", type(exc).__name__)
        return rows

    def _microphone_row(self) -> str:
        """Settings > Talk's microphone row: the one the last talk used, flagged when virtual; before a talk, the rule."""
        if self._last_mic is None:
            return "no talk yet: the microphone picked below, else the Windows default"
        name, follows = self._last_mic
        where = "the Windows default" if follows else "picked below"
        flag = " - a virtual microphone, silent unless its app runs: pick your real one below" \
            if talk.virtual_microphone(name) else ""
        return f"{name} ({where}){flag}"

    def _show_panel(self) -> None:
        if self._panel is not None:
            self._panel.show_state(ready=self._model_ready(), downloading=self._downloading,
                                   percent=self._download_percent, error=self._download_error,
                                   size_text=self._model.size_text,
                                   addons_missing=bool(self._audio_missing() or self._speech_missing()))

    def download(self) -> None:
        """The owner clicked Download: the model comes from Hugging Face into its own folder (checked, resumable)."""
        if self._downloading or self._model_ready():
            return
        self._downloading, self._download_percent, self._download_error = True, 0, ""
        self._download_cancel.clear()
        logger.info("Talk: the owner clicked Download (%s)", self._model.name)

        def progress(done: int, total: int) -> None:
            if self._threaded:
                self._download_progress.emit(int(done), int(total))
            else:
                self._on_download_progress(int(done), int(total))

        def work() -> None:
            downloader = self._downloader_factory(self._models_root, self._model, progress, self._download_cancel)
            error = downloader.run()
            if self._threaded:
                self._downloaded.emit(error)
            else:
                self._on_downloaded(error)

        self._show_panel()
        if self._threaded:
            threading.Thread(target=work, name="talk-download", daemon=True).start()
        else:
            work()

    def _on_download_progress(self, done: int, total: int) -> None:
        percent = min(100, int(done * 100 / total)) if total > 0 else 0
        if percent != self._download_percent:
            self._download_percent = percent
            self._show_panel()

    def _on_downloaded(self, error: str) -> None:
        self._downloading = False
        self._download_error = error or ""
        logger.info("Talk: the model download ended (%s)", error or "ready")
        self._show_panel()
        self._refresh_settings()
        if not error:
            self.warm_up()                          # warm_at_open: loaded now, not on the first talk

    # ---- the app closing ------------------------------------------------------------------------------------

    def shutdown(self) -> None:
        """The microphone closes (a talk under way is cancelled), a download stops and the speech process ends."""
        self._closing = True
        self._download_cancel.set()
        self._chime_timer.stop()
        if self._session is not None:
            self._finish(talk.END_CANCEL)
        self._state = IDLE
        self._heard_clip = b""
        self._wake_talk = False
        client, self._client = self._client, None
        if client is not None:
            threading.Thread(target=client.close, name="talk-speech-close", daemon=True).start()
