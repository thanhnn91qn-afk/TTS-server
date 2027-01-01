"""Microphone capture for the STT tab: 16 kHz mono WAV, what TinyASR wants."""

import tempfile
import wave
from pathlib import Path
from typing import Optional

SAMPLE_RATE = 16000


class RecorderUnavailable(RuntimeError):
    """No input device, or sounddevice/PortAudio is missing."""


class Recorder:
    def __init__(self) -> None:
        self._stream = None
        self._frames: list[bytes] = []

    @property
    def available(self) -> bool:
        try:
            import sounddevice  # noqa: F401
        except Exception:
            return False
        return True

    @property
    def is_recording(self) -> bool:
        return self._stream is not None

    @property
    def seconds(self) -> float:
        return sum(len(frame) for frame in self._frames) / (2 * SAMPLE_RATE)

    def start(self) -> None:
        if self._stream is not None:
            return
        try:
            import sounddevice as sd
        except Exception as exc:  # PortAudio missing
            raise RecorderUnavailable(f"Không dùng được micro: {exc}") from exc

        self._frames = []

        def callback(indata, frames, time_info, status) -> None:
            self._frames.append(bytes(indata))

        try:
            stream = sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                callback=callback,
            )
            stream.start()
        except Exception as exc:
            raise RecorderUnavailable(f"Không mở được micro: {exc}") from exc
        self._stream = stream

    def stop(self) -> Optional[Path]:
        """Stop recording and return the WAV file, or None when nothing was captured."""
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        if not self._frames:
            return None

        handle = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        handle.close()
        path = Path(handle.name)
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes(b"".join(self._frames))
        self._frames = []
        return path

    def cancel(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        self._frames = []
