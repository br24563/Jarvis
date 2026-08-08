"""Text-to-speech: async edge-tts synthesis with pygame playback and a
two-tier (memory + disk) cache so repeated phrases are instant.
"""
from __future__ import annotations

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


class TTSEngine:
    """Async edge-tts → pygame playback with optional file cache."""

    def __init__(self, state: JarvisState) -> None:
        self.state = state
        self.cfg = state.settings
        pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=512)
        state.pygame_init = True
        # In-memory cache: text → path (avoids disk hash on every speak())
        self._mem_cache: dict[str, pathlib.Path] = {}
        log.debug("TTS engine ready (voice=%s)", self.cfg.tts_voice)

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

    def _play_file(self, path: pathlib.Path) -> None:
        try:
            pygame.mixer.music.load(str(path))
            pygame.mixer.music.set_volume(self.state.volume)
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy():
                time.sleep(0.05)
        except Exception as exc:
            log.error("Pygame playback error: %s", exc)

    # ── Public API ─────────────────────────────────────────────────────────────
    def speak(self, text: str, *, cache: bool = True) -> None:
        """Synthesise and play text; thread-safe, blocking until done."""
        if self.state.muted or not text.strip():
            return

        text = text.strip()
        cached = self._cache_path(text)

        with self.state.tts_lock:
            # Memory cache check first (no disk I/O)
            if cache and text in self._mem_cache:
                p = self._mem_cache[text]
                if p.exists():
                    log.debug("TTS memory cache hit.")
                    p.touch(exist_ok=True)  # bump mtime for LRU eviction
                    self._play_file(p)
                    return
                else:
                    del self._mem_cache[text]

            # Disk cache check
            if cache and cached.exists():
                log.debug("TTS disk cache hit: %s", cached.name)
                cached.touch(exist_ok=True)  # bump mtime for LRU eviction
                self._mem_cache[text] = cached
                self._play_file(cached)
                return

            out = cached if cache else self.state.mk_temp(".mp3")
            try:
                asyncio.run(self._synthesize(text, out))
                if cache:
                    self._mem_cache[text] = out
                    self._prune_disk_cache()
                self._play_file(out)
            except Exception as exc:
                log.error("TTS synthesis failed: %s", exc)
            finally:
                if not cache and out.exists():
                    try:
                        out.unlink()
                    except Exception:
                        pass

    def speak_async(self, text: str) -> threading.Thread:
        """Fire-and-forget speak in a daemon thread."""
        t = threading.Thread(target=self.speak, args=(text,), daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        if self.state.pygame_init:
            pygame.mixer.music.stop()
