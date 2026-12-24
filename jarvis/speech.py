"""Turns text that is still being written into speech.

SentenceBuffer cuts a stream of fragments into sentences; SpeechStream speaks
them in order, preparing the next one while the current one plays.
"""
from __future__ import annotations

import unicodedata

from .deps import pathlib, queue, re, threading, log
from .tts import TTSEngine

# A full stop after one of these does not end a sentence. Single letters
# ("J. Smith", "3 p.m.") are handled separately.
_ABBREVIATIONS = frozenset({
    "dr", "mr", "mrs", "ms", "prof", "st", "jr", "sr", "vs", "etc", "approx",
    "e.g", "i.e", "a.m", "p.m", "no",
})
_END = re.compile(r"[.!?…]+[\"'”’)\]]*(?=\s)|\n")
_MAX_SENTENCE = 300


class SentenceBuffer:
    def __init__(self) -> None:
        self._text = ""

    def feed(self, piece: str) -> list[str]:
        """Add text; return the sentences it completed."""
        self._text += piece
        done: list[str] = []
        start = 0
        for m in _END.finditer(self._text):
            sentence = self._text[start:m.end()]
            if m.group() == "." and self._not_an_end(sentence):
                continue
            done.append(sentence)
            start = m.end()
        self._text = self._text[start:]
        while len(self._text) > _MAX_SENTENCE:
            window = self._text[:_MAX_SENTENCE]
            cut = max(window.rfind(", "), window.rfind("; ")) + 1
            cut = cut or window.rfind(" ") + 1 or _MAX_SENTENCE
            done.append(self._text[:cut])
            self._text = self._text[cut:]
        return [s.strip() for s in done if s.strip()]

    def flush(self) -> list[str]:
        """Whatever is left, finished or not."""
        rest = self.feed("\n")
        self._text = ""
        return rest

    @staticmethod
    def _not_an_end(sentence: str) -> bool:
        words = sentence[:-1].split()
        if not words:
            return True
        last = words[-1].lower().lstrip("\"'“(")
        return (last in _ABBREVIATIONS
                or (len(last) == 1 and last.isalpha() and last != "i")
                or (len(words) == 1 and last.isdigit()))     # "1. First item"


def clean_for_speech(text: str) -> str:
    """Drop everything that is formatting rather than words."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "the link", text)
    text = re.sub(r"^\s*(?:#{1,6}|[-*•>])\s+", "", text)
    text = text.replace("`", "")
    text = re.sub(r"(?<!\w)([*_]{1,3})(\S(?:.*?\S)?)\1(?!\w)", r"\2", text)
    # Emoji and dingbats; "°" and the like are below this range and are read out
    text = "".join(c for c in text if ord(c) < 0x2190
                   or unicodedata.category(c) not in ("So", "Sk", "Mn", "Cf"))
    return re.sub(r"\s+", " ", text).strip()


class SpeechStream:
    """
    One spoken reply. feed() text as it arrives, then finish().

    Goes silent for good if TTSEngine.interrupt() is called at any point after
    it was created, including before the first word.
    """

    def __init__(self, tts: TTSEngine) -> None:
        self.tts = tts
        # True for replies worth keeping on disk because they will be said again
        self.cache = False
        self.started = False
        self._epoch = tts.epoch
        self._buffer = SentenceBuffer()
        self._to_prepare: queue.Queue = queue.Queue()
        self._to_play: queue.Queue = queue.Queue(maxsize=2)
        self._done = threading.Event()

    @property
    def _live(self) -> bool:
        return self._epoch == self.tts.epoch

    def feed(self, text: str) -> None:
        self._enqueue(self._buffer.feed(text))

    def finish(self) -> None:
        self._enqueue(self._buffer.flush())
        if self.started:
            self._to_prepare.put(None)
        else:
            self._done.set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._done.wait(timeout)

    def _enqueue(self, sentences: list[str]) -> None:
        for sentence in map(clean_for_speech, sentences):
            if not any(c.isalnum() for c in sentence):
                continue
            if not self.started:
                self.started = True
                self.tts.hold(self)
                threading.Thread(target=self._prepare, daemon=True).start()
                threading.Thread(target=self._play, daemon=True).start()
            self._to_prepare.put(sentence)

    def _prepare(self) -> None:
        while (sentence := self._to_prepare.get()) is not None:
            path: pathlib.Path | None = None
            if self._live and not self.tts.state.muted:
                try:
                    path = self.tts.prepare(sentence, cache=self.cache)
                except Exception as exc:
                    log.error("TTS synthesis failed: %s", exc)
            if path is not None:
                self._to_play.put((sentence, path))
        self._to_play.put(None)

    def _play(self) -> None:
        try:
            while (item := self._to_play.get()) is not None:
                sentence, path = item
                with self.tts.state.tts_lock:
                    self.tts.play(sentence, path, self._epoch)
                self.tts.discard(path)
        finally:
            self.tts.release(self)
            self._done.set()
