import tempfile
import wave
from pathlib import Path
from typing import Iterator, Optional

import pytest
from fastapi.testclient import TestClient

from app.engines.base import (
    SynthesisOptions,
    UnknownVoiceError,
    UnsupportedFeatureError,
    Voice,
)
from app.engines.stt_base import (
    STT_SAMPLE_RATE,
    Segment,
    SttLanguage,
    Transcript,
    UnknownLanguageError,
)
from app.stt_engine import SttEngine
from app.tts_engine import TtsEngine


def write_silent_wav(path: Path, sample_rate: int = 48000, frames: int = 480) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x00\x00" * frames)
    return path


class FakeBackend:
    """In-memory backend so the API can be tested without loading a model."""

    name = "fake"
    model_name = "fake-model"
    sample_rate = 48000
    supports_streaming = True
    supports_cloning = True

    def __init__(self) -> None:
        self.voices = [
            Voice(id="Adam", label="Adam (nam miền Nam)", source="preset"),
            Voice(id="Trúc Ly", label="Trúc Ly (nữ miền Bắc)", source="preset"),
        ]
        self.synthesize_calls: list[tuple[str, Optional[str], SynthesisOptions]] = []
        self.stream_calls: list[tuple[str, Optional[str], SynthesisOptions]] = []

    def default_voice(self) -> Optional[str]:
        return "Adam"

    def list_voices(self) -> list[Voice]:
        return list(self.voices)

    def _check(self, voice: Optional[str]) -> None:
        if voice is not None and voice not in {item.id for item in self.voices}:
            raise UnknownVoiceError(f"Voice '{voice}' does not exist.")

    def synthesize(self, text: str, voice: Optional[str], options: SynthesisOptions) -> Path:
        self._check(voice)
        self.synthesize_calls.append((text, voice, options))
        handle = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        handle.close()
        return write_silent_wav(Path(handle.name))

    def stream_pcm(
        self, text: str, voice: Optional[str], options: SynthesisOptions
    ) -> Iterator[bytes]:
        self._check(voice)
        self.stream_calls.append((text, voice, options))
        for _ in range(3):
            yield b"\x01\x00" * 100

    def add_voice(self, name: str, wav_path: Path) -> Voice:
        voice = Voice(id=name, label=name, source="custom")
        self.voices.append(voice)
        return voice

    def close(self) -> None:
        return None


class NoFeatureBackend(FakeBackend):
    """Stands in for the Piper fallback: one voice, no streaming, no cloning."""

    name = "piper"
    model_name = "vi_VN-vais1000-medium"
    sample_rate = 22050
    supports_streaming = False
    supports_cloning = False

    def __init__(self) -> None:
        super().__init__()
        self.voices = [
            Voice(
                id="vi_VN-vais1000-medium",
                label="vi_VN-vais1000-medium",
                source="piper",
            )
        ]

    def default_voice(self) -> Optional[str]:
        return "vi_VN-vais1000-medium"

    def stream_pcm(self, text, voice, options):
        raise UnsupportedFeatureError("Piper fallback does not support streaming.")

    def add_voice(self, name: str, wav_path: Path) -> Voice:
        raise UnsupportedFeatureError("Piper fallback cannot clone voices.")


class FakeSttBackend:
    """In-memory STT backend: no native library, no model pack."""

    name = "fake-stt"

    def __init__(self, reason: Optional[str] = None) -> None:
        self.reason = reason
        self.languages = [
            SttLanguage(code="vi", label="Tiếng Việt", model="vi.tzf"),
            SttLanguage(code="en", label="Tiếng Anh", model="en-ru-uk.tzf"),
        ]
        self.calls: list[tuple[int, str]] = []
        self.closed = False

    def unavailable_reason(self) -> Optional[str]:
        return self.reason

    def list_languages(self) -> list[SttLanguage]:
        return list(self.languages)

    def transcribe(self, samples, language: str) -> Transcript:
        if language.lower() not in {item.code.lower() for item in self.languages}:
            raise UnknownLanguageError(
                f"No installed TinyASR pack covers language '{language}'."
            )
        self.calls.append((len(samples), language))
        return Transcript(
            text="xin chào",
            language=language,
            duration=len(samples) / STT_SAMPLE_RATE,
            segments=[
                Segment(text="xin", start=0.0, end=0.3),
                Segment(text="chào", start=0.3, end=0.6),
            ],
        )

    def info(self) -> dict:
        return {
            "library": "fake",
            "library_version": 10,
            "models_dir": "fake",
            "threads": 1,
            "packs": ["vi.tzf", "en-ru-uk.tzf"],
            "loaded_packs": [],
        }

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def fake_backend() -> FakeBackend:
    return FakeBackend()


@pytest.fixture
def stt_backend() -> FakeSttBackend:
    return FakeSttBackend()


@pytest.fixture
def stt_engine(tmp_path: Path, stt_backend: FakeSttBackend) -> SttEngine:
    instance = SttEngine(backend=stt_backend)
    instance.settings_path = tmp_path / "stt" / "settings.json"
    return instance


@pytest.fixture
def engine(tmp_path: Path, fake_backend: FakeBackend) -> TtsEngine:
    instance = TtsEngine(backend=fake_backend)
    instance.voices_dir = tmp_path / "voices"
    instance.sample_dir = instance.voices_dir / "samples"
    instance.settings_path = instance.voices_dir / "settings.json"
    return instance


@pytest.fixture
def client(monkeypatch, engine: TtsEngine, stt_engine: SttEngine) -> TestClient:
    import app.main

    monkeypatch.setattr(app.main, "engine", engine)
    monkeypatch.setattr(app.main, "stt", stt_engine)
    return TestClient(app.main.app)
