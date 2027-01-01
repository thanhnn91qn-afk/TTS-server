from dataclasses import dataclass, field
from typing import Optional, Protocol

import numpy as np

STT_SAMPLE_RATE = 16000  # what TinyASR expects: mono float32 at 16 kHz


@dataclass(frozen=True)
class SttLanguage:
    code: str
    label: str
    model: str  # file name of the language pack that covers this code


@dataclass(frozen=True)
class Segment:
    text: str
    start: float
    end: float


@dataclass
class Transcript:
    text: str
    language: str
    duration: float  # seconds of audio transcribed
    segments: list[Segment] = field(default_factory=list)


class SttError(Exception):
    """Base error for every STT backend."""


class SttUnavailableError(SttError):
    """No usable STT engine on this machine (library or model pack missing)."""


class UnknownLanguageError(SttError):
    """Requested language has no installed model pack."""


class AudioReadError(SttError):
    """Uploaded audio could not be decoded."""


class SttBackend(Protocol):
    name: str

    def unavailable_reason(self) -> Optional[str]:
        """None when the backend can run, otherwise why it cannot."""
        ...

    def list_languages(self) -> list[SttLanguage]: ...

    def transcribe(self, samples: "np.ndarray", language: str) -> Transcript: ...

    def info(self) -> dict: ...

    def close(self) -> None: ...
