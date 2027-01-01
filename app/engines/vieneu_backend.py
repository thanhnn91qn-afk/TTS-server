import inspect
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Iterator, Optional

from app.engines.base import SynthesisOptions, UnknownVoiceError, Voice


def _env_float(name: str) -> Optional[float]:
    raw = os.getenv(name, "").strip()
    return float(raw) if raw else None


def _env_int(name: str) -> Optional[int]:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw else None


def float_to_pcm16(samples: Any) -> bytes:
    import numpy as np

    array = np.asarray(samples, dtype="float32")
    clipped = np.clip(array, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def model_is_cached() -> bool:
    """denoiser.onnx is the last file VieNeu fetches, so having it means having them all."""
    from huggingface_hub import constants

    cache = Path(constants.HF_HUB_CACHE)
    return any(cache.glob("models--*VieNeu-TTS-v3*/snapshots/*/denoiser.onnx"))


class VieneuBackend:
    """VieNeu-TTS v3 Turbo: 20 preset voices, cloned voices, 48 kHz, streaming."""

    name = "vieneu"
    supports_streaming = True
    supports_cloning = True

    def __init__(self, voices_dir: Path) -> None:
        self.voices_dir = voices_dir
        self.custom_dir = voices_dir / "custom"
        self.registry_path = voices_dir / "custom_voices.json"
        self.mode = os.getenv("VIENEU_MODE", "v3turbo").strip()
        self.model_backend = os.getenv("VIENEU_BACKEND", "auto").strip()
        self.precision = os.getenv("VIENEU_PRECISION", "fp32").strip()
        self.threads = _env_int("VIENEU_THREADS")
        self.configured_default = os.getenv("VIENEU_DEFAULT_VOICE", "").strip() or None
        # Unset means "let VieNeu use its own defaults" (v3 Turbo: 0.8 / 25).
        self.temperature = _env_float("VIENEU_TEMPERATURE")
        self.top_k = _env_int("VIENEU_TOP_K")
        self.model_name = f"VieNeu-TTS-{self.mode}"
        self.sample_rate = 48000
        self._tts: Any = None
        self._infer_params: set[str] = set()
        self._stream_params: set[str] = set()
        self._custom_voices: dict[str, str] = {}

    # --- loading -----------------------------------------------------------

    def load(self) -> None:
        from vieneu import Vieneu

        kwargs: dict[str, Any] = {"mode": self.mode}
        if self.model_backend:
            kwargs["backend"] = self.model_backend
        if self.precision:
            kwargs["precision"] = self.precision
        if self.threads:
            kwargs["threads"] = self.threads

        self._tts = self._create(Vieneu, kwargs)
        self.sample_rate = int(getattr(self._tts, "sample_rate", 48000))
        self.model_name = (
            f"VieNeu-TTS-{self.mode}-{self.precision}"
            if self.precision
            else f"VieNeu-TTS-{self.mode}"
        )

        self._infer_params = self._named_params(self._tts.infer)
        stream = getattr(self._tts, "infer_stream", None)
        self._stream_params = self._named_params(stream) if stream else set()
        self.supports_streaming = stream is not None
        self.supports_cloning = hasattr(self._tts, "add_voice")

        self.custom_dir.mkdir(parents=True, exist_ok=True)
        self._restore_custom_voices()

    @staticmethod
    def _create(factory: Any, kwargs: dict[str, Any]) -> Any:
        """Load from the local cache without asking Hugging Face first.

        That check costs several seconds per start, and at Windows logon the network
        is often not up yet. HF_HUB_OFFLINE, when set by the user, wins.
        """
        if os.getenv("HF_HUB_OFFLINE") or not model_is_cached():
            return factory(**kwargs)

        from huggingface_hub import constants

        constants.HF_HUB_OFFLINE = True
        try:
            return factory(**kwargs)
        except Exception as exc:  # e.g. another precision that was never downloaded
            print(f"Model not complete in the cache, going online: {exc}", flush=True)
        finally:
            constants.HF_HUB_OFFLINE = False
        return factory(**kwargs)

    @staticmethod
    def _named_params(func: Any) -> set[str]:
        try:
            return set(inspect.signature(func).parameters)
        except (TypeError, ValueError):
            return set()

    # --- voices ------------------------------------------------------------

    def default_voice(self) -> Optional[str]:
        if self.configured_default:
            return self.configured_default
        configured = getattr(self._tts, "_default_voice", None)
        if configured:
            return str(configured)
        voices = self.list_voices()
        return voices[0].id if voices else None

    def list_voices(self) -> list[Voice]:
        raw = self._tts.list_preset_voices() if self._tts else []
        voices: list[Voice] = []
        for item in raw:
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                label, voice_id = str(item[0]), str(item[1])
            else:
                label = voice_id = str(item)
            source = "custom" if voice_id in self._custom_voices else "preset"
            voices.append(Voice(id=voice_id, label=label, source=source))
        return voices

    def _resolve_voice(self, voice: Optional[str]) -> Optional[str]:
        if voice is None:
            return self.default_voice()
        if voice not in {item.id for item in self.list_voices()}:
            raise UnknownVoiceError(f"Voice '{voice}' does not exist.")
        return voice

    # --- synthesis ---------------------------------------------------------

    def _call_kwargs(
        self, allowed: set[str], voice: Optional[str], options: SynthesisOptions
    ) -> dict[str, Any]:
        temperature = options.temperature if options.temperature is not None else self.temperature
        top_k = options.top_k if options.top_k is not None else self.top_k

        kwargs: dict[str, Any] = {}
        if "voice" in allowed:
            kwargs["voice"] = voice
        if temperature is not None and "temperature" in allowed:
            kwargs["temperature"] = temperature
        if top_k is not None and "top_k" in allowed:
            kwargs["top_k"] = top_k
        return kwargs

    def synthesize(
        self, text: str, voice: Optional[str], options: SynthesisOptions
    ) -> Path:
        resolved = self._resolve_voice(voice)
        audio = self._tts.infer(
            text, **self._call_kwargs(self._infer_params, resolved, options)
        )

        handle = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        output_path = Path(handle.name)
        handle.close()
        self._tts.save(audio, output_path)
        return output_path

    def stream_pcm(
        self, text: str, voice: Optional[str], options: SynthesisOptions
    ) -> Iterator[bytes]:
        resolved = self._resolve_voice(voice)
        kwargs = self._call_kwargs(self._stream_params, resolved, options)
        for chunk in self._tts.infer_stream(text, **kwargs):
            data = float_to_pcm16(chunk)
            if data:
                yield data

    # --- voice cloning -----------------------------------------------------

    def add_voice(self, name: str, wav_path: Path) -> Voice:
        self.custom_dir.mkdir(parents=True, exist_ok=True)
        stored = self.custom_dir / f"{name}{Path(wav_path).suffix.lower()}"
        if Path(wav_path).resolve() != stored.resolve():
            shutil.copyfile(wav_path, stored)

        self._tts.add_voice(name, str(stored))
        self._custom_voices[name] = str(stored)
        self._write_registry()
        return Voice(id=name, label=name, source="custom")

    def _restore_custom_voices(self) -> None:
        """Re-enroll voices cloned in earlier sessions from their stored samples."""
        if not self.registry_path.exists() or not self.supports_cloning:
            return
        try:
            entries = json.loads(self.registry_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Could not read cloned voice registry: {exc}", flush=True)
            return

        for name, path in entries.items():
            audio = Path(path)
            if not audio.exists():
                continue
            try:
                self._tts.add_voice(name, str(audio))
                self._custom_voices[name] = str(audio)
            except Exception as exc:
                print(f"Could not restore cloned voice '{name}': {exc}", flush=True)

    def _write_registry(self) -> None:
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        self.registry_path.write_text(
            json.dumps(self._custom_voices, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def close(self) -> None:
        close = getattr(self._tts, "close", None)
        if close:
            close()
        self._tts = None
