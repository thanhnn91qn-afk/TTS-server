import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Iterator, Optional

from app.engines.base import (
    SynthesisOptions,
    UnknownVoiceError,
    UnsupportedFeatureError,
    Voice,
)


class PiperBackend:
    """Fallback backend: the single Piper ONNX voice shipped with the project."""

    name = "piper"
    supports_streaming = False
    supports_cloning = False

    def __init__(self) -> None:
        self.exe = Path(os.getenv("PIPER_EXE", "piper/piper.exe"))
        self.model_path = Path(
            os.getenv("PIPER_MODEL", "models/vi_VN-vais1000-medium.onnx")
        )
        self.model_name = os.getenv("PIPER_MODEL_NAME", "vi_VN-vais1000-medium")
        self.sample_rate = 22050

    def load(self) -> None:
        if not self.exe.exists():
            raise FileNotFoundError(f"Piper executable not found: {self.exe}")
        if not self.model_path.exists():
            raise FileNotFoundError(f"Piper model not found: {self.model_path}")
        self.sample_rate = self._read_sample_rate()

    def _read_sample_rate(self) -> int:
        config = self.model_path.with_suffix(".onnx.json")
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
            return int(data["audio"]["sample_rate"])
        except Exception:
            return 22050

    def default_voice(self) -> Optional[str]:
        return self.model_name

    def list_voices(self) -> list[Voice]:
        return [Voice(id=self.model_name, label=self.model_name, source="piper")]

    def _check_voice(self, voice: Optional[str]) -> None:
        if voice is not None and voice != self.model_name:
            raise UnknownVoiceError(
                f"Piper fallback only provides the voice '{self.model_name}'."
            )

    def synthesize(
        self, text: str, voice: Optional[str], options: SynthesisOptions
    ) -> Path:
        self._check_voice(voice)

        handle = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        output_path = Path(handle.name)
        handle.close()

        subprocess.run(
            [
                str(self.exe),
                "--model",
                str(self.model_path),
                "--output_file",
                str(output_path),
            ],
            input=text,
            text=True,
            encoding="utf-8",
            check=True,
            capture_output=True,
        )
        return output_path

    def stream_pcm(
        self, text: str, voice: Optional[str], options: SynthesisOptions
    ) -> Iterator[bytes]:
        raise UnsupportedFeatureError(
            "Piper fallback does not support streaming. Start the VieNeu engine for that."
        )

    def add_voice(self, name: str, wav_path: Path) -> Voice:
        raise UnsupportedFeatureError(
            "Piper fallback cannot clone voices. Start the VieNeu engine for that."
        )

    def close(self) -> None:
        return None
