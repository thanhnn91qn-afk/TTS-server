import json
import wave
from pathlib import Path

import numpy as np
import pytest

from app.audio_io import read_mono_16k, resample_to_16k
from app.engines.stt_base import (
    AudioReadError,
    SttUnavailableError,
    UnknownLanguageError,
)
from tests.conftest import write_silent_wav


def write_tone_wav(path: Path, sample_rate: int = 48000, seconds: float = 0.5,
                   channels: int = 1) -> Path:
    frames = int(sample_rate * seconds)
    tone = np.sin(2 * np.pi * 440 * np.arange(frames) / sample_rate)
    pcm = (tone * 16000).astype("<i2")
    if channels > 1:
        pcm = np.repeat(pcm[:, None], channels, axis=1).reshape(-1)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())
    return path


def upload(path: Path, field: str = "file"):
    return {field: (path.name, path.read_bytes(), "audio/wav")}


# --- audio decoding -------------------------------------------------------


def test_read_resamples_to_16k(tmp_path: Path):
    path = write_tone_wav(tmp_path / "tone.wav", sample_rate=48000, seconds=0.5)
    samples = read_mono_16k(path)
    assert samples.dtype == np.float32
    assert abs(len(samples) - 8000) <= 2  # 0.5 s at 16 kHz


def test_read_mixes_stereo_to_mono(tmp_path: Path):
    path = write_tone_wav(tmp_path / "stereo.wav", sample_rate=16000, channels=2)
    samples = read_mono_16k(path)
    assert samples.ndim == 1
    assert abs(len(samples) - 8000) <= 2


def test_read_rejects_garbage(tmp_path: Path):
    path = tmp_path / "broken.wav"
    path.write_bytes(b"this is not audio")
    with pytest.raises(AudioReadError):
        read_mono_16k(path)


def test_resample_keeps_16k_untouched():
    samples = np.ones(100, dtype=np.float32)
    assert resample_to_16k(samples, 16000) is not None
    assert len(resample_to_16k(samples, 16000)) == 100


# --- engine ---------------------------------------------------------------


def test_default_language_is_vietnamese(stt_engine):
    assert stt_engine.default_language() == "vi"


def test_default_language_falls_back_to_installed_pack(stt_engine, stt_backend):
    stt_backend.languages = [item for item in stt_backend.languages if item.code != "vi"]
    assert stt_engine.default_language() == "en"


def test_set_default_language_persists(stt_engine):
    assert stt_engine.set_default_language("en") == "en"
    saved = json.loads(stt_engine.settings_path.read_text(encoding="utf-8"))
    assert saved == {"default_language": "en"}
    assert stt_engine.default_language() == "en"


def test_set_default_language_rejects_unknown(stt_engine):
    with pytest.raises(UnknownLanguageError):
        stt_engine.set_default_language("fr")


def test_transcribe_uses_default_language(stt_engine, stt_backend, tmp_path: Path):
    path = write_tone_wav(tmp_path / "a.wav")
    transcript = stt_engine.transcribe_file(path)
    assert transcript.text == "xin chào"
    assert stt_backend.calls[0][1] == "vi"


def test_transcribe_without_engine_raises(tmp_path: Path, stt_engine, stt_backend):
    stt_backend.reason = "TinyASR library not found at native/tinyasr.dll."
    path = write_tone_wav(tmp_path / "a.wav")
    with pytest.raises(SttUnavailableError):
        stt_engine.transcribe_file(path)


def test_unavailable_engine_lists_no_languages(stt_engine, stt_backend):
    stt_backend.reason = "no pack"
    assert stt_engine.list_languages() == []
    assert stt_engine.status()["available"] is False
    assert stt_engine.status()["reason"] == "no pack"


# --- API ------------------------------------------------------------------


def test_status_endpoint(client):
    response = client.get("/stt/status")
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True
    assert body["backend"] == "fake-stt"
    assert body["default_language"] == "vi"
    assert {"code": "vi", "label": "Tiếng Việt", "model": "vi.tzf"} in body["languages"]


def test_languages_endpoint(client):
    body = client.get("/stt/languages").json()
    assert body["default_language"] == "vi"
    assert [item["code"] for item in body["languages"]] == ["vi", "en"]


def test_stt_defaults_to_vietnamese(client, stt_backend, tmp_path: Path):
    path = write_tone_wav(tmp_path / "a.wav")
    response = client.post("/stt", files=upload(path))
    assert response.status_code == 200
    body = response.json()
    assert body["text"] == "xin chào"
    assert body["language"] == "vi"
    assert body["duration"] > 0
    assert "segments" not in body
    assert stt_backend.calls[0][1] == "vi"


def test_stt_accepts_explicit_language(client, stt_backend, tmp_path: Path):
    path = write_tone_wav(tmp_path / "a.wav")
    response = client.post("/stt", files=upload(path), data={"language": "en"})
    assert response.status_code == 200
    assert response.json()["language"] == "en"
    assert stt_backend.calls[0][1] == "en"


def test_stt_returns_segments_on_request(client, tmp_path: Path):
    path = write_tone_wav(tmp_path / "a.wav")
    response = client.post("/stt", files=upload(path), data={"segments": "true"})
    assert response.json()["segments"][0] == {"text": "xin", "start": 0.0, "end": 0.3}


def test_stt_rejects_unknown_language(client, tmp_path: Path):
    path = write_tone_wav(tmp_path / "a.wav")
    response = client.post("/stt", files=upload(path), data={"language": "fr"})
    assert response.status_code == 404
    assert response.json()["available_languages"] == ["vi", "en"]


def test_stt_rejects_unsupported_format(client, tmp_path: Path):
    path = tmp_path / "note.txt"
    path.write_text("hello", encoding="utf-8")
    response = client.post("/stt", files={"file": (path.name, path.read_bytes())})
    assert response.status_code == 400
    assert ".wav" in response.json()["detail"]


def test_stt_rejects_empty_upload(client):
    response = client.post("/stt", files={"file": ("empty.wav", b"", "audio/wav")})
    assert response.status_code == 400
    assert "empty" in response.json()["detail"].lower()


def test_stt_rejects_undecodable_audio(client):
    response = client.post(
        "/stt", files={"file": ("broken.wav", b"not audio at all", "audio/wav")}
    )
    assert response.status_code == 400
    assert "decode" in response.json()["detail"].lower()


def test_stt_reports_missing_engine(client, stt_backend, tmp_path: Path):
    stt_backend.reason = "TinyASR library not found at native/tinyasr.dll."
    path = write_silent_wav(tmp_path / "a.wav")
    response = client.post("/stt", files=upload(path))
    assert response.status_code == 503
    assert "tinyasr" in response.json()["detail"].lower()


def test_set_language_endpoint(client, stt_engine):
    response = client.put("/stt/language", json={"language": "en"})
    assert response.status_code == 200
    assert response.json() == {"default_language": "en"}
    assert stt_engine.default_language() == "en"


def test_set_language_endpoint_rejects_unknown(client):
    response = client.put("/stt/language", json={"language": "fr"})
    assert response.status_code == 404


def test_set_language_endpoint_needs_engine(client, stt_backend):
    stt_backend.reason = "no pack"
    response = client.put("/stt/language", json={"language": "vi"})
    assert response.status_code == 503


def test_tts_endpoints_still_work(client):
    """The STT additions must not disturb the API the user's clients already call."""
    assert client.get("/health").json()["status"] == "ok"
    assert client.post("/tts", json={"text": "xin chào"}).status_code == 200
