import sys
from pathlib import Path

import pytest

from app.engines.base import UnsupportedFeatureError
from app.tts_engine import TtsEngine, wav_header
from tests.conftest import FakeBackend, NoFeatureBackend


def test_project_root_follows_the_exe_when_frozen(tmp_path, monkeypatch):
    """The packaged .exe finds scripts/ and logs/ next to itself, not next to the source."""
    from manager.paths import project_root

    assert project_root() == Path(__file__).resolve().parent.parent

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "TTS-Manager.exe"))

    assert project_root() == tmp_path


def test_wav_header_describes_a_streamable_mono_pcm16_file():
    header = wav_header(48000)

    assert len(header) == 44
    assert header[:4] == b"RIFF"
    assert header[8:12] == b"WAVE"
    assert int.from_bytes(header[24:28], "little") == 48000  # sample rate
    assert int.from_bytes(header[34:36], "little") == 16  # bits per sample


def test_engine_falls_back_to_piper_when_vieneu_fails(monkeypatch):
    engine = TtsEngine()
    monkeypatch.setenv("TTS_FALLBACK_TO_PIPER", "true")

    def broken_vieneu():
        raise RuntimeError("model download failed")

    monkeypatch.setattr(engine, "_load_vieneu", broken_vieneu)
    monkeypatch.setattr(engine, "_load_piper", lambda: engine.use_backend(NoFeatureBackend()))

    engine.load()

    assert engine.backend == "piper"
    assert engine.is_loaded is True


def test_engine_reraises_when_fallback_is_disabled(monkeypatch):
    engine = TtsEngine()
    monkeypatch.setenv("TTS_FALLBACK_TO_PIPER", "false")
    monkeypatch.setattr(
        engine, "_load_vieneu", lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    )

    with pytest.raises(RuntimeError, match="boom"):
        engine.load()


def test_streaming_is_refused_by_backends_that_cannot_do_it(tmp_path):
    engine = TtsEngine(backend=NoFeatureBackend())
    engine.voices_dir = tmp_path

    with pytest.raises(UnsupportedFeatureError):
        next(engine.stream("Chào bạn"))


def test_cloning_is_refused_by_backends_that_cannot_do_it(tmp_path):
    engine = TtsEngine(backend=NoFeatureBackend())
    engine.voices_dir = tmp_path

    with pytest.raises(UnsupportedFeatureError):
        engine.add_voice("Tôi", tmp_path / "ref.wav")


def test_cloning_invalidates_the_cached_sample(tmp_path):
    backend = FakeBackend()
    engine = TtsEngine(backend=backend)
    engine.voices_dir = tmp_path / "voices"
    engine.sample_dir = engine.voices_dir / "samples"

    engine.voice_sample("Adam")
    assert len(backend.synthesize_calls) == 1

    engine.add_voice("Adam", tmp_path / "ref.wav")
    engine.voice_sample("Adam")

    assert len(backend.synthesize_calls) == 2


def test_voice_sample_survives_a_temp_dir_on_another_drive(tmp_path, monkeypatch):
    """Regression: os.replace cannot cross drives (temp on C:, project on E:)."""

    def cross_device(self, target):
        raise OSError(17, "The system cannot move the file to a different disk drive")

    monkeypatch.setattr(Path, "replace", cross_device)
    engine = TtsEngine(backend=FakeBackend())
    engine.voices_dir = tmp_path / "voices"
    engine.sample_dir = engine.voices_dir / "samples"

    sample = engine.voice_sample("Adam")

    assert sample.exists()
    assert sample.read_bytes().startswith(b"RIFF")


def test_default_voice_survives_a_restart(tmp_path):
    def build() -> TtsEngine:
        instance = TtsEngine()
        instance.voices_dir = tmp_path
        instance.settings_path = tmp_path / "settings.json"
        instance.use_backend(FakeBackend())
        return instance

    first = build()
    first.set_default_voice("Trúc Ly")

    restarted = build()

    assert restarted.default_voice() == "Trúc Ly"


def test_a_saved_default_that_no_longer_exists_falls_back_to_the_backend(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text('{"default_voice": "Giọng đã xoá"}', encoding="utf-8")

    engine = TtsEngine()
    engine.voices_dir = tmp_path
    engine.settings_path = settings
    engine.use_backend(FakeBackend())

    assert engine.default_voice() == "Adam"


def test_streaming_response_starts_with_a_wav_header_only_in_wav_mode(tmp_path):
    engine = TtsEngine(backend=FakeBackend())
    engine.voices_dir = tmp_path

    wav_chunks = list(engine.stream("Chào", container="wav"))
    pcm_chunks = list(engine.stream("Chào", container="pcm"))

    assert wav_chunks[0][:4] == b"RIFF"
    assert b"".join(pcm_chunks) == b"\x01\x00" * 300


def test_vieneu_loads_offline_then_falls_back_online(monkeypatch):
    from huggingface_hub import constants

    from app.engines import vieneu_backend

    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.setattr(vieneu_backend, "model_is_cached", lambda: True)
    attempts = []

    def factory(**kwargs):
        attempts.append(constants.HF_HUB_OFFLINE)
        if constants.HF_HUB_OFFLINE:
            raise OSError("graph missing from the cache")
        return "model"

    assert vieneu_backend.VieneuBackend._create(factory, {}) == "model"
    assert attempts == [True, False]
    assert constants.HF_HUB_OFFLINE is False
