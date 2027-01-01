import io
import tempfile
import threading
import wave
from pathlib import Path
from typing import Iterable, Optional

try:  # optional: only needed for gapless streaming playback
    import sounddevice as _sounddevice
except Exception:  # pragma: no cover - depends on the machine's audio stack
    _sounddevice = None


def pcm_to_wav(pcm: bytes, sample_rate: int, channels: int = 1) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm)
    return buffer.getvalue()


class AudioPlayer:
    """Plays WAV bytes via winsound, and PCM streams via sounddevice when present."""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._temp_path: Optional[Path] = None

    @property
    def has_low_latency_output(self) -> bool:
        return _sounddevice is not None

    def play_wav(self, data: bytes) -> None:
        import winsound

        handle = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        handle.write(data)
        handle.close()

        self._cleanup_temp()
        self._temp_path = Path(handle.name)
        winsound.PlaySound(
            str(self._temp_path), winsound.SND_FILENAME | winsound.SND_ASYNC
        )

    def play_pcm_stream(self, sample_rate: int, chunks: Iterable[bytes]) -> int:
        """Blocking playback of PCM s16le chunks. Returns bytes played."""
        self._stop_event.clear()

        if _sounddevice is None:
            buffered = bytearray()
            for chunk in chunks:
                if self._stop_event.is_set():
                    break
                buffered.extend(chunk)
            self.play_wav(pcm_to_wav(bytes(buffered), sample_rate))
            return len(buffered)

        played = 0
        stream = _sounddevice.RawOutputStream(
            samplerate=sample_rate, channels=1, dtype="int16"
        )
        stream.start()
        try:
            for chunk in chunks:
                if self._stop_event.is_set():
                    break
                stream.write(chunk)
                played += len(chunk)
        finally:
            stream.stop()
            stream.close()
        return played

    def stop(self) -> None:
        self._stop_event.set()
        try:
            import winsound

            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass

    def _cleanup_temp(self) -> None:
        if self._temp_path:
            try:
                self._temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._temp_path = None
