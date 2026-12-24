"""Text-to-speech: async edge-tts synthesis with pygame playback and a
two-tier (memory + disk) cache so repeated phrases are instant.

speak() says one phrase and waits. Replies that are still being written go
through speech.SpeechStream, which uses prepare() and play() below. Either can
be cut off with interrupt().
"""
from __future__ import annotations

from . import local_voice
from .deps import edge_tts, pygame, asyncio, threading, time, re, pathlib, hashlib, log
from .models import JarvisState


def _tts_cache_key(text: str) -> str:
    """
    Stable, process-independent cache filename for a TTS phrase.

    Uses hashlib rather than the builtin hash() — Python randomizes str
    hashing per-process by default (PYTHONHASHSEED), so hash(text) used to
    produce a different filename every run and the on-disk cache never hit
    across restarts. hashlib.sha256 is deterministic across processes and
    machines, so the same phrase always maps to the same file.
    """
    slug = re.sub(r"[^a-z0-9]", "_", text.lower())[:60]
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return f"{slug}_{digest}.mp3"


ONLINE_TIMEOUT = 8.0      # seconds to wait for an online voice
STAY_OFFLINE = 60.0       # then use the local one this long before trying again


class TTSEngine:
    """Async edge-tts → pygame playback with optional file cache."""

    def __init__(self, state: JarvisState) -> None:
        self._setup(state)
        try:
            pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=512)
        except pygame.error as exc:
            # Still useful without a voice: replies are printed too
            state.muted = True
            log.warning("No usable sound output (%s).", exc)
            print("🔇  No sound output found, so replies will only be printed.")
            return
        state.pygame_init = True
        log.debug("TTS engine ready (voice=%s)", self.cfg.tts_voice)

    def _setup(self, state: JarvisState) -> None:
        self.state = state
        self.cfg = state.settings
        self._count_lock = threading.Lock()
        # Phrases and replies being said or waiting -> outlives an interrupt?
        self._holders: dict[object, bool] = {}
        self._saying = ""
        self._offline_until = 0.0
        self.epoch = 0             # goes up by one with every interrupt()
        # In-memory cache: text → path (avoids disk hash on every speak())
        self._mem_cache: dict[str, pathlib.Path] = {}

    # ── Internal helpers ───────────────────────────────────────────────────────
    def _cache_path(self, text: str) -> pathlib.Path:
        return self.cfg.tts_cache_dir / _tts_cache_key(text)

    def _prune_disk_cache(self) -> None:
        """
        Keep at most `tts_cache_max_files` clips on disk, evicting the
        least-recently-used ones first (by mtime — see the `.touch()` calls
        on cache hits below). Without this, a cache that never expired old
        entries (because every restart used to produce fresh, never-reused
        filenames — see _tts_cache_key) would grow without bound.
        """
        try:
            limit = self.cfg.tts_cache_max_files
            files = sorted(
                self.cfg.tts_cache_dir.glob("*.mp3"),
                key=lambda p: p.stat().st_mtime,
            )
            excess = len(files) - limit
            for f in files[:max(0, excess)]:
                f.unlink(missing_ok=True)
        except Exception as exc:
            log.debug("TTS cache prune failed: %s", exc)

    async def _synthesize(self, text: str, out_path: pathlib.Path) -> None:
        communicate = edge_tts.Communicate(
            text,
            self.cfg.tts_voice,
            rate=self.cfg.tts_rate,
            pitch=self.cfg.tts_pitch,
            volume=self.cfg.tts_volume,
        )
        await communicate.save(str(out_path))

    def _start_playback(self, path: pathlib.Path) -> None:
        pygame.mixer.music.load(str(path))
        pygame.mixer.music.set_volume(self.state.volume)
        pygame.mixer.music.play()

    def _playing(self) -> bool:
        return pygame.mixer.music.get_busy()

    def _stop_playback(self) -> None:
        pygame.mixer.music.stop()
        pygame.mixer.music.unload()   # Windows can't delete a loaded file

    # ── Who has the floor ──────────────────────────────────────────────────────
    @property
    def busy(self) -> bool:
        """Jarvis is speaking, or about to say something it already has."""
        return bool(self._holders)

    @property
    def now_saying(self) -> str:
        return self._saying

    def hold(self, who: object, *, survives: bool = False) -> None:
        with self._count_lock:
            self._holders[who] = survives

    def release(self, who: object) -> None:
        with self._count_lock:
            self._holders.pop(who, None)

    def interrupt(self) -> None:
        """
        Stop the current phrase and every reply started before now. A timer or
        reminder still waiting its turn is not lost: it is said afterwards.
        """
        with self._count_lock:
            self.epoch += 1
            self._holders = {w: True for w, survives in self._holders.items() if survives}

    # ── Building blocks (also used by SpeechStream) ────────────────────────────
    def prepare(self, text: str, *, cache: bool) -> pathlib.Path:
        """Return an audio file for `text`, making it if necessary."""
        known = self._mem_cache.get(text) or self._cache_path(text)
        if known.exists():
            known.touch(exist_ok=True)  # bump mtime for LRU eviction
            self._mem_cache[text] = known
            return known
        if time.monotonic() < self._offline_until:
            return self._prepare_locally(text)
        out = known if cache else self.state.mk_temp(".mp3")
        # Written elsewhere first: a half-written file must never look cached
        partial = self.state.mk_temp(".part.mp3")
        try:
            asyncio.run(asyncio.wait_for(self._synthesize(text, partial), ONLINE_TIMEOUT))
            partial.replace(out)
        except Exception as exc:
            if not local_voice.available():
                raise
            log.warning("Online voice failed (%s: %s); using the local one.",
                        type(exc).__name__, exc)
            self._offline_until = time.monotonic() + STAY_OFFLINE
            return self._prepare_locally(text)
        finally:
            self.state.drop_temp(partial)
        if cache:
            self._mem_cache[text] = out
            self._prune_disk_cache()
        return out

    def _prepare_locally(self, text: str) -> pathlib.Path:
        """Never cached, so the better voice is back as soon as it can be."""
        out = self.state.mk_temp(".wav")
        local_voice.synthesize(text, out)
        return out

    def play(self, text: str, path: pathlib.Path, epoch: int) -> None:
        """Play a prepared file. The caller holds state.tts_lock."""
        if epoch != self.epoch or self.state.muted:
            return
        self._saying = text
        try:
            self._start_playback(path)
            while self._playing() and epoch == self.epoch:
                time.sleep(0.02)
        except Exception as exc:
            log.error("Pygame playback error: %s", exc)
        finally:
            self._saying = ""
            try:
                self._stop_playback()
            except Exception as exc:
                log.debug("Stopping playback failed: %s", exc)

    def discard(self, path: pathlib.Path) -> None:
        """Delete a file from prepare(), unless it is a cached one."""
        if path.parent != self.cfg.tts_cache_dir:
            self.state.drop_temp(path)

    # ── Public API ─────────────────────────────────────────────────────────────
    def speak(self, text: str, *, cache: bool = True) -> None:
        """Synthesise and play text; thread-safe, blocking until done."""
        text = text.strip()
        if self.state.muted or not text:
            return
        me = object()
        self.hold(me, survives=True)
        try:
            with self.state.tts_lock:
                self.hold(me)
                epoch = self.epoch
                try:
                    path = self.prepare(text, cache=cache)
                except Exception as exc:
                    log.error("TTS synthesis failed: %s", exc)
                    return
                self.play(text, path, epoch)
                self.discard(path)
        finally:
            self.release(me)

    def speak_async(self, text: str) -> threading.Thread:
        """Fire-and-forget speak in a daemon thread."""
        t = threading.Thread(target=self.speak, args=(text,), daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        if self.state.pygame_init:
            pygame.mixer.music.stop()
