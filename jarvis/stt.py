"""Speech-to-text: microphone capture via sounddevice with simple
energy-based voice-activity detection, transcribed offline by
faster-whisper. Includes best-effort microphone auto-selection for
Windows (PyAudio) and other platforms (sounddevice).
"""
from __future__ import annotations

from collections import deque
from typing import Callable

from .deps import sr, WhisperModel, sd, sf, np, queue, threading, time, tempfile, pathlib, re, log, IS_WINDOWS, fuzz
from .models import JarvisState
from .dispatcher import SILENCE_PHRASES


def _pick_best_windows_mic() -> int | None:
    """
    On Windows, pick the best physical microphone device index.
    Prefers named hardware mics over virtual Sound Mapper entries.
    Returns None if nothing suitable found (falls back to system default).
    """
    try:
        import pyaudio
        pa = pyaudio.PyAudio()
        candidates = []
        skip_keywords = ("mapper", "primary sound capture", "output", "speakers",
                         "headphone", "omnisonic", "hdmi", "loopback")
        prefer_keywords = ("microphone", "mic", "input", "stereo mix", "array")

        for i in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(i)
            if info["maxInputChannels"] < 1:
                continue
            name_low = info["name"].lower()
            # Skip virtual/output devices
            if any(kw in name_low for kw in skip_keywords):
                continue
            # Score: prefer devices with "microphone" or "mic" in the name
            score = sum(2 if kw in name_low else 0 for kw in prefer_keywords)
            candidates.append((score, i, info["name"]))
            log.debug("Mic candidate: [%d] %s (score=%d)", i, info["name"], score)

        pa.terminate()

        if not candidates:
            return None

        # Pick highest score; on tie prefer lower index (more likely default)
        candidates.sort(key=lambda x: (-x[0], x[1]))
        best_score, best_idx, best_name = candidates[0]
        log.info("Best mic: [%d] %s", best_idx, best_name)
        return best_idx
    except Exception as exc:
        log.debug("_pick_best_windows_mic failed: %s", exc)
        return None


def _pick_best_sounddevice_mic() -> int | None:
    """
    Pick the best input device via sounddevice.
    Prefers named hardware mics over virtual/output devices.
    Returns None to use sounddevice default.
    """
    try:
        devices = sd.query_devices()
        skip_kw = ("mapper", "primary", "output", "speakers", "headphone",
                   "omnisonic", "hdmi", "loopback", "stereo mix")
        prefer_kw = ("microphone", "mic", "array", "input", "realtek")
        candidates = []
        for i, dev in enumerate(devices):
            if dev["max_input_channels"] < 1:
                continue
            name_low = dev["name"].lower()
            if any(kw in name_low for kw in skip_kw):
                continue
            score = sum(2 for kw in prefer_kw if kw in name_low)
            candidates.append((score, i, dev["name"]))
            log.debug("SD mic candidate: [%d] %s (score=%d)", i, dev["name"], score)
        if not candidates:
            return None
        candidates.sort(key=lambda x: (-x[0], x[1]))
        best_score, best_idx, best_name = candidates[0]
        log.info("Best sounddevice mic: [%d] %s", best_idx, best_name)
        return best_idx
    except Exception as exc:
        log.debug("_pick_best_sounddevice_mic failed: %s", exc)
        return None


# ──────────────────────────────────────────────────────────────────────────────
# §8  STT engine (faster-whisper + sounddevice audio capture)
# ──────────────────────────────────────────────────────────────────────────────
class AudioDeviceError(Exception):
    """
    Raised for a genuine audio-device failure (stream won't open, or a
    read call raises) — distinct from a plain `None` return, which means
    "no speech this cycle" (the normal, expected outcome of a VAD
    timeout in continuous listening and should never trigger backoff).
    Callers use this distinction to back off only on real device trouble.
    """


def classify_interrupt(
    heard: str, saying: str, wake_words: tuple[str, ...],
) -> str | None:
    """
    Decide whether something heard while Jarvis is talking is the user cutting
    in: "stop", "wake" or None.

    `saying` is what Jarvis itself is saying at the time. The microphone picks
    that up too, so a word in it never counts. Only the exact wake word counts,
    not its usual mishearings: "Paris" in an answer is not "Jarvis".
    """
    def words(t: str) -> str:
        return " ".join(re.findall(r"[a-z0-9']+", t.lower().replace("’", "'")))

    heard, saying = f" {words(heard)} ", f" {words(saying)} "
    if " stop " in heard and " stop " not in saying:
        return "stop"
    if heard.strip() in SILENCE_PHRASES and heard not in saying:
        return "stop"
    if any(f" {w} " in heard and f" {w} " not in saying for w in map(words, wake_words)):
        return "wake"
    return None


# What Whisper tends to "hear" in noise; it learned from subtitled videos
_IMAGINED = frozenset({
    "you", "thank you", "thanks", "thank you very much", "thank you so much",
    "thanks for watching", "thank you for watching", "bye", "bye bye", "so", "okay",
    "please subscribe", "subtitles by the amara org community",
})


class STTEngine:
    """
    Audio capture via sounddevice (bypasses SpeechRecognition's mic layer,
    which is broken on Python 3.14) with simple energy-based VAD, feeding
    directly into faster-whisper for fully offline transcription.
    """

    # Sample rate Whisper expects
    WHISPER_RATE = 16000

    def __init__(self, state: JarvisState) -> None:
        self.state = state
        self.cfg = state.settings
        self._load_whisper()
        self._init_audio()

    def _load_whisper(self) -> None:
        log.info(
            "Loading Whisper model '%s' on %s …",
            self.cfg.whisper_model_size,
            self.cfg.whisper_device,
        )
        try:
            self.state.whisper_model = WhisperModel(
                self.cfg.whisper_model_size,
                device=self.cfg.whisper_device,
                compute_type=self.cfg.whisper_compute_type,
            )
            log.info("Whisper model loaded.")
        except Exception as exc:
            log.critical("Failed to load Whisper model: %s", exc)
            raise

    def _init_audio(self) -> None:
        """Resolve the device index and verify sounddevice can open it."""
        # Resolve device index
        if self.cfg.mic_index is not None:
            self._device_index: int | None = self.cfg.mic_index
        elif IS_WINDOWS:
            self._device_index = _pick_best_sounddevice_mic()
        else:
            self._device_index = None  # sounddevice default

        # Verify the device is openable
        try:
            test = sd.rec(
                int(0.1 * self.WHISPER_RATE),
                samplerate=self.WHISPER_RATE,
                channels=1,
                dtype="float32",
                device=self._device_index,
            )
            sd.wait()
            self.state.microphone = True   # sentinel: mic is available
            log.info(
                "Audio device ready (device_index=%s, rate=%d Hz).",
                self._device_index, self.WHISPER_RATE,
            )
        except Exception as exc:
            log.warning("Audio device test failed: %s", exc)
            log.warning("Falling back to default audio device.")
            self._device_index = None
            try:
                test = sd.rec(
                    int(0.1 * self.WHISPER_RATE),
                    samplerate=self.WHISPER_RATE,
                    channels=1,
                    dtype="float32",
                )
                sd.wait()
                self.state.microphone = True
                log.info("Default audio device is working.")
            except Exception as exc2:
                log.error("No working audio input device found: %s", exc2)
                self.state.microphone = None

        # Measure ambient noise level for VAD threshold
        self._noise_level: float = self.cfg.mic_energy_threshold / 32768.0
        self._calibrated = False
        # Persistent stream (opened on first listen, kept open)
        self._stream: sd.InputStream | None = None
        self._chunk_size: int = int(self.WHISPER_RATE * 0.1)

    # ── VAD + capture ─────────────────────────────────────────────────────────
    def calibrate(self) -> None:
        """Measure ambient noise for 1 second to set the VAD threshold."""
        if self._calibrated or self.state.microphone is None:
            return
        self._calibrated = True
        print("🔊  Calibrating for ambient noise (1 second) — stay quiet …")
        try:
            audio = sd.rec(
                self.WHISPER_RATE,   # 1 second
                samplerate=self.WHISPER_RATE,
                channels=1,
                dtype="float32",
                device=self._device_index,
            )
            sd.wait()
            rms = float(np.sqrt(np.mean(audio ** 2)))
            # Set threshold at 3x ambient RMS (speech is ~10-50x ambient)
            self._noise_level = max(rms * 3.0, 0.003)
            log.info(
                "Calibration done. Ambient RMS=%.4f, VAD threshold=%.4f",
                rms, self._noise_level,
            )
            print(f"✅  Calibrated. Noise floor: {rms:.4f}, "
                  f"Speech threshold: {self._noise_level:.4f}\n")
        except Exception as exc:
            log.warning("Calibration failed: %s — using default threshold.", exc)
            print("⚠️   Calibration failed — using default threshold.\n")

    def _open_stream(self) -> bool:
        """Open a persistent InputStream. Call once; reuse across all phrases."""
        if self._stream is not None:
            return True
        try:
            CHUNK = int(self.WHISPER_RATE * 0.1)
            self._stream = sd.InputStream(
                samplerate=self.WHISPER_RATE,
                channels=1,
                dtype="float32",
                blocksize=CHUNK,
                device=self._device_index,
            )
            self._stream.start()
            self._chunk_size = CHUNK
            log.debug("Persistent audio stream opened.")
            return True
        except Exception as exc:
            log.warning("Could not open audio stream: %s", exc)
            self._stream = None
            return False

    def reconnect(self) -> None:
        """
        Look for the microphone again after it was unplugged. The audio system
        only notices devices that come and go when it is started afresh.
        """
        self.close_stream()
        try:
            sd._terminate()
            sd._initialize()
        except Exception as exc:
            log.debug("Restarting audio input failed: %s", exc)

    def close_stream(self) -> None:
        """Close the persistent stream (called on shutdown)."""
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def listen_for_wake_word(
        self, wake_engine: "WakeWordEngine", abort: Callable[[], bool] | None = None,
    ) -> bool:
        """
        Continuously read small chunks from the persistent stream and feed
        them to `wake_engine` until its confidence score crosses
        `settings.wakeword_threshold`, or `self.state.running` goes False
        (clean shutdown), or `abort()` says to do something else. Returns
        True on detection, False otherwise.

        This is the cheap, continuous path: each iteration is one small
        ONNX inference call on ~80ms of audio, versus the old approach of
        running full VAD phrase-capture + Whisper transcription on every
        utterance just to check its text for the wake word.
        """
        from .wakeword import FRAME_SAMPLES  # local import avoids a cycle

        if not self._open_stream():
            log.warning("Could not open audio stream for wake-word listening; "
                        "retrying shortly.")
            time.sleep(1.0)  # avoid a tight busy-loop while the device is down
            return False

        consecutive_errors = 0
        while self.state.running and not (abort is not None and abort()):
            try:
                chunk, overflowed = self._stream.read(FRAME_SAMPLES)
                if overflowed:
                    log.debug("Audio buffer overflow during wake-word listen.")
                score = wake_engine.process_chunk(chunk)
                if not wake_engine.available:
                    # Inference failed inside the engine and it disabled
                    # itself — nothing more we can do on this path.
                    return False
                if score >= self.state.settings.wakeword_threshold:
                    log.info("Wake word detected (score=%.2f).", score)
                    return True
                consecutive_errors = 0
            except Exception as exc:
                log.debug("Wake-word listen error: %s", exc)
                consecutive_errors += 1
                if consecutive_errors >= 20:
                    log.warning("Repeated wake-word listen errors; backing off.")
                    time.sleep(1.0)
                    return False
                time.sleep(0.05)
        return False

    def settle(self) -> None:
        """Let the last of Jarvis's own voice die away, unheard."""
        if self._open_stream():
            try:
                self._stream.read(int(self.WHISPER_RATE * 0.25))
            except Exception as exc:
                self.close_stream()
                raise AudioDeviceError(str(exc)) from exc

    def listen_for_interrupt(
        self,
        is_busy: Callable[[], bool],
        now_saying: Callable[[], str],
        wake_engine: "WakeWordEngine | None" = None,
    ) -> str | None:
        """
        Listen while Jarvis is thinking or talking (`is_busy()`). Returns
        "stop" or "wake" as soon as the user cuts in, None once Jarvis is done.

        The wake word is caught by sound if that model is loaded. Everything
        loud enough is also transcribed, two seconds at a time at most, so
        "stop" gets through even while Jarvis's own voice fills the room.
        """
        from .wakeword import FRAME_SAMPLES  # local import avoids a cycle

        if not self._open_stream():
            raise AudioDeviceError("could not open audio input stream")

        chunk_secs = FRAME_SAMPLES / self.WHISPER_RATE
        max_chunks, max_quiet = round(2.0 / chunk_secs), round(0.3 / chunk_secs)
        frames: list[np.ndarray] = []
        loud = quiet = 0
        said: list[str] = []     # what Jarvis said around this stretch of audio

        while is_busy() and self.state.running:
            saying = now_saying()
            if saying and saying not in said[-1:]:
                said = [*said[-2:], saying]
            try:
                chunk, _ = self._stream.read(FRAME_SAMPLES)
            except Exception as exc:
                self.close_stream()
                raise AudioDeviceError(str(exc)) from exc

            if wake_engine is not None and wake_engine.available:
                if (wake_engine.process_chunk(chunk) >= self.cfg.wakeword_threshold
                        and classify_interrupt(self.cfg.wake_words[0], " ".join(said),
                                               self.cfg.wake_words)):
                    log.info("Wake word heard while busy.")
                    return "wake"

            if float(np.sqrt(np.mean(chunk ** 2))) > self._noise_level:
                frames.append(chunk.copy())
                loud += 1
                quiet = 0
            elif frames:
                frames.append(chunk.copy())
                quiet += 1

            if frames and (quiet >= max_quiet or len(frames) >= max_chunks):
                audio = np.concatenate(frames, axis=0).flatten()
                worth_it = loud >= 2     # a single loud chunk is a click or a knock
                frames, loud, quiet = [], 0, 0
                if worth_it:
                    try:
                        heard = self._transcribe(audio)
                    except Exception as exc:
                        log.warning("Transcription error: %s", exc)
                        continue
                    kind = classify_interrupt(heard, " ".join(said), self.cfg.wake_words)
                    if kind:
                        log.info("Interrupted (%s): %r", kind, heard)
                        return kind
        return None

    def _record_phrase(
        self,
        onset_timeout: float | None = None,
        abort: Callable[[], bool] | None = None,
    ) -> np.ndarray | None:
        """
        Record one phrase from the persistent stream. Gives up and returns
        None if nobody starts speaking within `onset_timeout` seconds, or if
        `abort()` turns true before anyone does.
        Waits for VAD onset, records until silence, returns float32 array.
        No stream open/close overhead — the stream stays open between calls.

        Raises AudioDeviceError on a genuine device failure (stream won't
        open, or a read call raises) so callers can back off — as opposed
        to returning None, which means "no speech this cycle" and should
        loop again immediately.
        """
        if not self._open_stream():
            raise AudioDeviceError("could not open audio input stream")

        MAX_SILENCE_CHUNKS = int(self.cfg.mic_pause_threshold / 0.1)
        MAX_PHRASE_CHUNKS = int(self.cfg.mic_phrase_timeout / 0.1)

        frames: list[np.ndarray] = []
        silence_count = 0
        speaking = False
        waited = 0
        # Speech starts softly: keep the moment before it got loud enough, or
        # the first sound of the sentence is lost
        before: deque = deque(maxlen=2)

        try:
            while True:
                if not speaking:
                    if abort is not None and abort():
                        return None
                    if onset_timeout is not None and waited * 0.1 >= onset_timeout:
                        return None
                    waited += 1
                chunk, overflowed = self._stream.read(self._chunk_size)
                if overflowed:
                    log.debug("Audio buffer overflow — stream too slow.")
                rms = float(np.sqrt(np.mean(chunk ** 2)))

                if rms > self._noise_level:
                    if not speaking:
                        speaking = True
                        frames.extend(before)
                        log.debug("Speech start (RMS=%.4f)", rms)
                    frames.append(chunk.copy())
                    silence_count = 0
                elif speaking:
                    frames.append(chunk.copy())
                    silence_count += 1
                    if silence_count >= MAX_SILENCE_CHUNKS:
                        break
                else:
                    before.append(chunk.copy())

                if len(frames) >= MAX_PHRASE_CHUNKS:
                    break

        except Exception as exc:
            log.warning("Recording error: %s", exc)
            # Stream may be broken; close so it reopens next call
            self.close_stream()
            raise AudioDeviceError(str(exc)) from exc

        if not frames:
            return None

        audio = np.concatenate(frames, axis=0).flatten()
        log.debug("Recorded %.2fs (%d frames)", len(audio) / self.WHISPER_RATE, len(frames))
        return audio

    # ── Transcription ─────────────────────────────────────────────────────────
    def _transcribe(self, audio: np.ndarray) -> str:
        """Run faster-whisper on a float32 mono array."""
        segments, _ = self.state.whisper_model.transcribe(
            audio,
            language=self.cfg.whisper_language,
            beam_size=self.cfg.whisper_beam_size,
            vad_filter=True,
            condition_on_previous_text=False,  # no hallucination chaining
            temperature=0.0,                   # greedy decoding (faster, deterministic)
        )
        segments = list(segments)
        text = " ".join(seg.text for seg in segments).strip()
        log.debug("Whisper → %r", text)
        plain = " ".join(re.findall(r"[a-z]+", text.lower()))
        doubt = max((getattr(seg, "no_speech_prob", 0.0) for seg in segments), default=0.0)
        if plain in _IMAGINED and doubt > 0.4:
            log.debug("Probably noise, not speech (%.2f)", doubt)
            return ""
        return text

    def listen_once(
        self,
        onset_timeout: float | None = None,
        abort: Callable[[], bool] | None = None,
    ) -> str | None:
        """
        Wait for speech, record it, transcribe it.
        Returns transcription string or None if nothing heard (see
        _record_phrase for the two ways of giving up early).
        """
        if self.state.microphone is None:
            log.error("listen_once called but no audio device is available.")
            return None

        if not self._calibrated:
            self.calibrate()

        audio = self._record_phrase(onset_timeout, abort)
        if audio is None or len(audio) == 0:
            return None

        # Show a visual indicator that transcription is in progress
        print("⏳  Transcribing …", end="\r", flush=True)
        try:
            result = self._transcribe(audio)
            print(" " * 20, end="\r", flush=True)  # clear indicator
            return result
        except Exception as exc:
            log.warning("Transcription error: %s", exc)
            return None

    # Keep transcribe_audio_data for the --test-mic command which uses sr.AudioData
    def transcribe_audio_data(self, audio: "sr.AudioData") -> str:
        """Convert sr.AudioData → transcribed string (used by test-mic only)."""
        raw = audio.get_wav_data()
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        return self._transcribe(arr)

    # Common Whisper mishearings of "Jarvis" and wake phrases
    _WAKE_MISHEARS: tuple[str, ...] = (
        "travis", "ferris", "service", "davis", "harris", "paris",
        "boris", "norris", "morris", "mavis", "elvis", "axis",
        "hey service", "hey travis", "ok travis", "ok service",
        "chassis", "harvest", "cargoes", "jarvis.",
    )

    def contains_wake_word(self, text: str) -> tuple[bool, str]:
        """
        Return (found, remaining_text_after_wake_word).

        Detection strategy (in order):
          1. Exact substring match for any configured wake word
          2. Fuzzy match of the FIRST word(s) against wake words
             (catches Whisper mishearing "Jarvis" as "Travis" etc.)
          3. Known mishear list as a final safety net
        """
        if not text or not text.strip():
            return False, text

        low = text.lower().strip()
        # Strip leading punctuation Whisper sometimes adds
        low = low.lstrip(".,!?- ")

        # ── Strategy 1: exact substring ───────────────────────────────────────
        for ww in sorted(self.cfg.wake_words, key=len, reverse=True):
            if low.startswith(ww):
                rest = low[len(ww):].strip(" ,.!?")
                log.debug("Wake word exact-start: %r", ww)
                return True, rest
            if ww in low:
                idx = low.index(ww) + len(ww)
                rest = low[idx:].strip(" ,.!?")
                log.debug("Wake word exact-mid: %r", ww)
                return True, rest

        # ── Strategy 2: fuzzy match on the first 1-3 words ───────────────────
        words = low.split()
        for n in (3, 2, 1):
            if len(words) < n:
                continue
            candidate = " ".join(words[:n])
            for ww in self.cfg.wake_words:
                score = fuzz.ratio(candidate, ww)
                if score >= 75:
                    rest = " ".join(words[n:]).strip(" ,.!?")
                    log.info(
                        "Wake word fuzzy match: %r ~ %r (score=%d)",
                        candidate, ww, score
                    )
                    return True, rest

        # ── Strategy 3: known mishear list ────────────────────────────────────
        for mishear in self._WAKE_MISHEARS:
            if low.startswith(mishear):
                rest = low[len(mishear):].strip(" ,.!?")
                log.info("Wake word mishear caught: %r → jarvis", mishear)
                return True, rest

        return False, text
