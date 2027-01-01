"""Decoding of uploaded recordings into the mono 16 kHz float audio STT needs."""

from math import gcd
from pathlib import Path

import numpy as np

from app.engines.stt_base import STT_SAMPLE_RATE, AudioReadError

# What libsndfile (via soundfile) reads on a plain pip install.
SUPPORTED_SUFFIXES = {
    ".wav",
    ".flac",
    ".ogg",
    ".opus",
    ".mp3",
    ".aiff",
    ".aif",
    ".au",
}


def resample_to_16k(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    if sample_rate == STT_SAMPLE_RATE:
        return np.ascontiguousarray(samples, dtype=np.float32)

    from scipy.signal import resample_poly

    divisor = gcd(int(sample_rate), STT_SAMPLE_RATE)
    resampled = resample_poly(
        samples, STT_SAMPLE_RATE // divisor, int(sample_rate) // divisor
    )
    return np.ascontiguousarray(resampled, dtype=np.float32)


def read_mono_16k(path: Path) -> np.ndarray:
    """Read any libsndfile-readable file as mono float32 at 16 kHz."""
    import soundfile as sf

    try:
        samples, sample_rate = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception as exc:  # soundfile raises RuntimeError/LibsndfileError
        raise AudioReadError(f"Could not decode the audio file: {exc}") from exc

    if samples.size == 0:
        raise AudioReadError("The audio file contains no samples.")

    mono = samples.mean(axis=1) if samples.shape[1] > 1 else samples[:, 0]
    return resample_to_16k(mono, int(sample_rate))
