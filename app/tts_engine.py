import hashlib
import json
import os
import re
import shutil
import struct
from pathlib import Path
from threading import RLock
from typing import Iterator, Optional

from app.engines.base import (
    Backend,
    SynthesisOptions,
    UnknownVoiceError,
    UnsupportedFeatureError,
    Voice,
)

SAMPLE_TEXT = os.getenv(
    "VOICE_SAMPLE_TEXT", "Xin chào, đây là giọng đọc mẫu của máy chủ TTS tiếng Việt."
)
STREAMING_DATA_SIZE = 0xFFFFFFFF


def wav_header(sample_rate: int, channels: int = 1, bits: int = 16) -> bytes:
    """WAV header for a stream whose length is not known up front."""
    byte_rate = sample_rate * channels * bits // 8
    block_align = channels * bits // 8
    return (
        b"RIFF"
        + struct.pack("<I", STREAMING_DATA_SIZE)
        + b"WAVEfmt "
        + struct.pack(
            "<IHHIIHH", 16, 1, channels, sample_rate, byte_rate, block_align, bits
        )
        + b"data"
        + struct.pack("<I", STREAMING_DATA_SIZE)
    )


def _safe_filename(voice_id: str) -> str:
    slug = re.sub(r"[^\w\s-]", "", voice_id, flags=re.UNICODE).strip().replace(" ", "_")
    digest = hashlib.sha1(voice_id.encode("utf-8")).hexdigest()[:8]
    return f"{slug or 'voice'}-{digest}.wav"


class TtsEngine:
    """Picks a backend (VieNeu, falling back to Piper) and serializes access to it."""

    def __init__(self, backend: Optional[Backend] = None) -> None:
        self.requested_engine = os.getenv("TTS_ENGINE", "vieneu").lower()
        self.voices_dir = Path(os.getenv("VOICES_DIR", "voices"))
        self.sample_dir = self.voices_dir / "samples"
        self.settings_path = self.voices_dir / "settings.json"
        self._backend: Optional[Backend] = backend
        self._ready = backend is not None
        self._default_override: Optional[str] = None
        self._lock = RLock()

    # --- lifecycle ---------------------------------------------------------

    @property
    def is_loaded(self) -> bool:
        return self._ready

    @property
    def backend(self) -> str:
        return self._backend.name if self._backend else "not_loaded"

    @property
    def model_name(self) -> str:
        return self._backend.model_name if self._backend else "not_loaded"

    @property
    def sample_rate(self) -> int:
        return self._backend.sample_rate if self._backend else 0

    @property
    def supports_streaming(self) -> bool:
        return bool(self._backend and self._backend.supports_streaming)

    @property
    def supports_cloning(self) -> bool:
        return bool(self._backend and self._backend.supports_cloning)

    def load(self) -> None:
        if self._ready:
            return

        with self._lock:
            if self._ready:
                return
            if self.requested_engine == "vieneu":
                try:
                    self._load_vieneu()
                    return
                except Exception as exc:
                    if os.getenv("TTS_FALLBACK_TO_PIPER", "true").lower() != "true":
                        raise
                    print(
                        f"VieNeu load failed, falling back to Piper: {exc}", flush=True
                    )
            self._load_piper()

    def _load_vieneu(self) -> None:
        from app.engines.vieneu_backend import VieneuBackend

        backend = VieneuBackend(self.voices_dir)
        backend.load()
        self.use_backend(backend)

    def _load_piper(self) -> None:
        from app.engines.piper_backend import PiperBackend

        backend = PiperBackend()
        backend.load()
        self.use_backend(backend)

    def use_backend(self, backend: Backend) -> None:
        """Install an already initialised backend (used by tests and embedders)."""
        with self._lock:
            self._backend = backend
            self._ready = True
            self._load_settings()

    def _require_backend(self) -> Backend:
        self.load()
        assert self._backend is not None
        return self._backend

    # --- voices ------------------------------------------------------------

    def list_voices(self) -> list[Voice]:
        return self._require_backend().list_voices()

    def default_voice(self) -> Optional[str]:
        """Voice used when a request omits one: the saved choice, else the backend's."""
        backend = self._require_backend()
        if self._default_override and self._default_override in {
            voice.id for voice in backend.list_voices()
        }:
            return self._default_override
        return backend.default_voice()

    def set_default_voice(self, voice_id: str) -> str:
        """Persist the server-wide default voice, so API calls without `voice` use it."""
        backend = self._require_backend()
        if voice_id not in {voice.id for voice in backend.list_voices()}:
            raise UnknownVoiceError(f"Voice '{voice_id}' does not exist.")

        self._default_override = voice_id
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(
            json.dumps({"default_voice": voice_id}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return voice_id

    def _load_settings(self) -> None:
        if not self.settings_path.exists():
            return
        try:
            saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Could not read {self.settings_path}: {exc}", flush=True)
            return
        self._default_override = saved.get("default_voice") or None

    def add_voice(self, name: str, wav_path: Path) -> Voice:
        backend = self._require_backend()
        if not backend.supports_cloning:
            raise UnsupportedFeatureError(
                f"Backend '{backend.name}' cannot clone voices."
            )
        with self._lock:
            voice = backend.add_voice(name, wav_path)
        self._clear_sample(voice.id)
        return voice

    def voice_sample(self, voice_id: str) -> Path:
        """Short WAV preview of a voice, generated once and cached on disk."""
        backend = self._require_backend()
        cached = self.sample_dir / _safe_filename(voice_id)
        if cached.exists():
            return cached

        with self._lock:
            generated = backend.synthesize(SAMPLE_TEXT, voice_id, SynthesisOptions())
        self.sample_dir.mkdir(parents=True, exist_ok=True)
        # shutil.move, not Path.replace: the temp file and the project often sit on
        # different drives on Windows.
        shutil.move(str(generated), str(cached))
        return cached

    def _clear_sample(self, voice_id: str) -> None:
        (self.sample_dir / _safe_filename(voice_id)).unlink(missing_ok=True)

    # --- synthesis ---------------------------------------------------------

    def synthesize(
        self,
        text: str,
        voice: Optional[str] = None,
        options: Optional[SynthesisOptions] = None,
    ) -> Path:
        backend = self._require_backend()
        with self._lock:
            return backend.synthesize(
                text, voice or self.default_voice(), options or SynthesisOptions()
            )

    def stream(
        self,
        text: str,
        voice: Optional[str] = None,
        options: Optional[SynthesisOptions] = None,
        container: str = "wav",
    ) -> Iterator[bytes]:
        backend = self._require_backend()
        if not backend.supports_streaming:
            raise UnsupportedFeatureError(
                f"Backend '{backend.name}' does not support streaming."
            )

        resolved = voice or self.default_voice()

        def generate() -> Iterator[bytes]:
            with self._lock:
                if container == "wav":
                    yield wav_header(backend.sample_rate)
                yield from backend.stream_pcm(
                    text, resolved, options or SynthesisOptions()
                )

        return generate()
