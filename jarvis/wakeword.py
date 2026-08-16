"""Optional, low-cost wake-word detection via openWakeWord.

openWakeWord (github.com/dscripka/openWakeWord) is free, MIT-licensed,
and runs fully locally/offline on CPU via ONNX — no account, no API key,
no cloud calls. It ships a small set of pretrained models, including one
literally named "hey_jarvis", making it a natural fit here.

When available, this replaces "run full Whisper transcription on every
utterance, then check the text for the wake word" with a much cheaper
streaming audio-level classifier: Whisper only has to run once a wake
word actually fires. When openwakeword isn't installed, or fails to load
for any reason, WakeWordEngine.available is False and JarvisApp falls
back to the original STTEngine.contains_wake_word() text-matching
approach — this feature is a pure efficiency upgrade, never a hard
requirement.
"""
from __future__ import annotations

from .deps import log, np, _HAS_OPENWAKEWORD, openwakeword_mod
from .models import JarvisState

# openWakeWord's small set of pretrained, wake-phrase-specific models.
# There is no generic "any word" mode — a wake word not in this map (or a
# custom `wake_words` setting) simply can't be matched at the audio level,
# and falls back to text-matching instead. `wakeword_model_name` in
# Settings can also be set directly to any of these (or a path to a
# custom-trained model file), bypassing this convenience lookup.
BUNDLED_MODEL_ALIASES = {
    "jarvis": "hey_jarvis",
    "hey jarvis": "hey_jarvis",
    "alexa": "alexa",
    "mycroft": "hey_mycroft",
    "hey mycroft": "hey_mycroft",
    "rhasspy": "hey_rhasspy",
    "hey rhasspy": "hey_rhasspy",
}

# openWakeWord's reference chunk size: 80ms of 16kHz mono audio. Its
# streaming API tolerates other chunk sizes (it buffers internally), but
# this is what its own examples use, so it's the safest default here too.
FRAME_SAMPLES = 1280


def _resolve_model_name(name: str) -> str:
    return BUNDLED_MODEL_ALIASES.get(name.strip().lower(), name.strip())


class WakeWordEngine:
    """
    Thin wrapper around openWakeWord's streaming Model. Construction never
    raises — any failure (package missing, model download failure,
    unexpected API shape) leaves `available` False and logs a clear
    warning explaining that Jarvis will fall back to text-based wake-word
    matching instead.
    """

    def __init__(self, state: JarvisState) -> None:
        self.state = state
        self.cfg = state.settings
        self._model = None
        self._model_name: str | None = None

        if not self.cfg.wakeword_model_enabled:
            log.info("Wake-word model disabled by setting; using text-based matching.")
            return
        if not _HAS_OPENWAKEWORD:
            log.info(
                "openwakeword not installed — using text-based wake-word matching. "
                "For lower-latency, lower-CPU wake detection: pip install openwakeword"
            )
            return

        model_name = _resolve_model_name(self.cfg.wakeword_model_name)
        try:
            # Pretrained bundled models are downloaded to a local cache on
            # first use (a few MB, one-time, like the Whisper model already
            # is) — never on every run.
            if hasattr(openwakeword_mod, "utils") and hasattr(
                openwakeword_mod.utils, "download_models"
            ):
                openwakeword_mod.utils.download_models([model_name])

            model_cls = getattr(openwakeword_mod, "Model", None)
            if model_cls is None:
                from openwakeword.model import Model as model_cls  # type: ignore

            self._model = model_cls(
                wakeword_models=[model_name], inference_framework="onnx",
            )
            self._model_name = model_name
            log.info("Wake-word model loaded: %s (threshold=%.2f)",
                     model_name, self.cfg.wakeword_threshold)
        except Exception as exc:
            log.warning(
                "Could not load openwakeword model '%s' (%s) — falling back "
                "to text-based wake-word matching.", model_name, exc,
            )
            self._model = None
            self._model_name = None

    @property
    def available(self) -> bool:
        return self._model is not None

    @property
    def model_name(self) -> str | None:
        return self._model_name

    def process_chunk(self, float_chunk: "np.ndarray") -> float:
        """
        Feed one chunk of mono float32 audio in [-1.0, 1.0] (as read from
        STTEngine's persistent InputStream); returns the model's
        confidence score for the configured wake word for this chunk
        (typically 0.0-1.0, occasionally slightly outside that range).
        Returns 0.0 if the engine isn't available or inference fails.
        """
        if self._model is None:
            return 0.0
        try:
            int16_chunk = (
                np.clip(float_chunk, -1.0, 1.0).flatten() * 32767
            ).astype(np.int16)
            predictions = self._model.predict(int16_chunk)
            return float(predictions.get(self._model_name, 0.0))
        except Exception as exc:
            log.debug("Wake-word inference error (disabling for this run): %s", exc)
            self._model = None
            return 0.0

    def reset(self) -> None:
        """
        Clear internal buffering after a detection, so the same trigger
        audio can't immediately re-fire. Safe no-op if unsupported.
        """
        if self._model is not None and hasattr(self._model, "reset"):
            try:
                self._model.reset()
            except Exception as exc:
                log.debug("Wake-word model reset failed (non-fatal): %s", exc)
