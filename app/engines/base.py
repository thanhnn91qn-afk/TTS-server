from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional, Protocol


@dataclass(frozen=True)
class Voice:
    id: str
    label: str
    source: str  # preset | custom | piper


@dataclass(frozen=True)
class SynthesisOptions:
    temperature: Optional[float] = None
    top_k: Optional[int] = None


class TtsError(Exception):
    """Base error for every TTS backend."""


class UnknownVoiceError(TtsError):
    """Requested voice id does not exist in the active backend."""


class UnsupportedFeatureError(TtsError):
    """Active backend cannot do what was asked (streaming, cloning, ...)."""


class Backend(Protocol):
    name: str
    model_name: str
    sample_rate: int
    supports_streaming: bool
    supports_cloning: bool

    def default_voice(self) -> Optional[str]: ...

    def list_voices(self) -> list[Voice]: ...

    def synthesize(self, text: str, voice: Optional[str], options: SynthesisOptions) -> Path: ...

    def stream_pcm(
        self, text: str, voice: Optional[str], options: SynthesisOptions
    ) -> Iterator[bytes]: ...

    def add_voice(self, name: str, wav_path: Path) -> Voice: ...

    def close(self) -> None: ...
