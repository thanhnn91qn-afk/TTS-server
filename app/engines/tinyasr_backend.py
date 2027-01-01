"""TinyASR (Telegram) speech recognition through its C API, called with ctypes.

The library is Rust with a C API and ships no Python binding, so `native/tinyasr.dll`
(built by scripts/setup_tinyasr.ps1) is loaded directly. Model packs are the
uncompressed `*.tzf` files in models/tinyasr/, next to silero_vad.onnx.
"""

import ctypes
import json
import os
import sys
from pathlib import Path
from typing import Optional

import numpy as np

from app.engines.stt_base import (
    STT_SAMPLE_RATE,
    Segment,
    SttError,
    SttLanguage,
    Transcript,
    UnknownLanguageError,
)

ERROR_BUFFER = 512
PUSH_FRAMES = STT_SAMPLE_RATE  # feed one second of audio per call

# Readable names for the codes TinyASR's packs use; anything else shows its code.
LANGUAGE_LABELS = {
    "vi": "Tiếng Việt",
    "en": "Tiếng Anh",
    "zh": "Tiếng Trung",
    "yue": "Tiếng Quảng Đông",
    "ja": "Tiếng Nhật",
    "ko": "Tiếng Hàn",
    "fr": "Tiếng Pháp",
    "de": "Tiếng Đức",
    "es": "Tiếng Tây Ban Nha",
    "it": "Tiếng Ý",
    "pt": "Tiếng Bồ Đào Nha",
    "ru": "Tiếng Nga",
    "uk": "Tiếng Ukraina",
    "th": "Tiếng Thái",
    "lo": "Tiếng Lào",
    "km": "Tiếng Khmer",
    "my": "Tiếng Miến Điện",
    "id": "Tiếng Indonesia",
    "ms": "Tiếng Malaysia",
    "hi": "Tiếng Hindi",
    "ar": "Tiếng Ả Rập",
    "nl": "Tiếng Hà Lan",
    "sv": "Tiếng Thụy Điển",
    "no": "Tiếng Na Uy",
    "da": "Tiếng Đan Mạch",
    "fi": "Tiếng Phần Lan",
    "pl": "Tiếng Ba Lan",
    "cs": "Tiếng Séc",
    "tr": "Tiếng Thổ Nhĩ Kỳ",
    "fa": "Tiếng Ba Tư",
    "he": "Tiếng Do Thái",
}


def library_file_name() -> str:
    if sys.platform == "win32":
        return "tinyasr.dll"
    if sys.platform == "darwin":
        return "libtinyasr.dylib"
    return "libtinyasr.so"


def default_thread_count() -> int:
    configured = os.getenv("TINYASR_THREADS", "").strip()
    if configured:
        return max(0, int(configured))
    return max(1, min(4, os.cpu_count() or 1))


def language_label(code: str) -> str:
    return LANGUAGE_LABELS.get(code.lower(), code)


class TinyAsrBackend:
    """One process-wide handle per language pack; packs load on first use."""

    name = "tinyasr"

    def __init__(
        self,
        models_dir: Optional[Path] = None,
        library: Optional[Path] = None,
        threads: Optional[int] = None,
    ) -> None:
        self.models_dir = Path(
            models_dir or os.getenv("TINYASR_MODELS_DIR", "models/tinyasr")
        )
        configured_library = os.getenv("TINYASR_LIBRARY", "").strip()
        self.library_path = Path(
            library or configured_library or Path("native") / library_file_name()
        )
        self.threads = default_thread_count() if threads is None else threads
        self.beam = int(os.getenv("TINYASR_BEAM", "0") or 0)

        self._lib: Optional[ctypes.CDLL] = None
        self._models: dict[Path, int] = {}  # pack file -> tinyasr_models*
        self.library_version: Optional[int] = None

    # --- availability ------------------------------------------------------

    @property
    def vad_path(self) -> Path:
        return self.models_dir / "silero_vad.onnx"

    def packs(self) -> list[Path]:
        if not self.models_dir.is_dir():
            return []
        return sorted(self.models_dir.glob("*.tzf"))

    def unavailable_reason(self) -> Optional[str]:
        if not self.library_path.exists():
            return (
                f"TinyASR library not found at {self.library_path}. "
                "Run scripts/setup_tinyasr.ps1 to build it."
            )
        if not self.vad_path.exists():
            return (
                f"silero_vad.onnx not found in {self.models_dir}. "
                "Run scripts/setup_tinyasr.ps1 to download the models."
            )
        if not self.packs():
            return (
                f"No TinyASR language pack (*.tzf) in {self.models_dir}. "
                "Run scripts/setup_tinyasr.ps1 to download one."
            )
        try:
            self._library()
        except OSError as exc:
            return f"TinyASR library could not be loaded: {exc}"
        return None

    # --- languages ---------------------------------------------------------

    def _pack_languages(self, pack: Path) -> list[str]:
        """Codes a pack covers: from the library when loaded, else its file name."""
        handle = self._models.get(pack)
        if handle:
            lib = self._library()
            count = lib.tinyasr_lang_count(handle)
            codes = []
            for index in range(count):
                raw = lib.tinyasr_lang(handle, index)
                if raw:
                    codes.append(raw.decode("utf-8"))
            if codes:
                return codes
        # HF pack files are named after their languages: vi.tzf, en-ru-uk.tzf
        return pack.stem.split("-")

    def list_languages(self) -> list[SttLanguage]:
        languages: list[SttLanguage] = []
        seen: set[str] = set()
        for pack in self.packs():
            for code in self._pack_languages(pack):
                if code.lower() in seen:
                    continue
                seen.add(code.lower())
                languages.append(
                    SttLanguage(code=code, label=language_label(code), model=pack.name)
                )
        return languages

    def _pack_for(self, language: str) -> Optional[Path]:
        wanted = language.strip().lower()
        for pack in self.packs():
            for code in self._pack_languages(pack):
                # "uz" also matches the pack's "uz-Latn", as tinyasr itself does
                if code.lower() == wanted or code.lower().startswith(wanted + "-"):
                    return pack
        return None

    # --- library -----------------------------------------------------------

    def _library(self) -> ctypes.CDLL:
        if self._lib is not None:
            return self._lib

        lib = ctypes.CDLL(str(self.library_path.resolve()))
        c_models = ctypes.c_void_p
        c_file = ctypes.c_void_p

        lib.tinyasr_version.argtypes = []
        lib.tinyasr_version.restype = ctypes.c_uint32
        lib.tinyasr_load_file.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_size_t,
        ]
        lib.tinyasr_load_file.restype = c_models
        lib.tinyasr_free.argtypes = [c_models]
        lib.tinyasr_free.restype = None
        lib.tinyasr_set_threads.argtypes = [c_models, ctypes.c_uint32]
        lib.tinyasr_set_threads.restype = None
        lib.tinyasr_lang_count.argtypes = [c_models]
        lib.tinyasr_lang_count.restype = ctypes.c_uint32
        lib.tinyasr_lang.argtypes = [c_models, ctypes.c_uint32]
        lib.tinyasr_lang.restype = ctypes.c_char_p
        lib.tinyasr_file_new.argtypes = [
            c_models,
            ctypes.c_char_p,
            ctypes.c_uint32,
            ctypes.c_char_p,
            ctypes.c_size_t,
        ]
        lib.tinyasr_file_new.restype = c_file
        lib.tinyasr_file_push.argtypes = [
            c_file,
            ctypes.POINTER(ctypes.c_float),
            ctypes.c_size_t,
        ]
        lib.tinyasr_file_push.restype = None
        lib.tinyasr_file_finish.argtypes = [c_file]
        lib.tinyasr_file_finish.restype = None
        lib.tinyasr_file_next.argtypes = [c_file]
        lib.tinyasr_file_next.restype = ctypes.c_char_p
        lib.tinyasr_file_free.argtypes = [c_file]
        lib.tinyasr_file_free.restype = None

        self._lib = lib
        self.library_version = int(lib.tinyasr_version())
        return lib

    def _load_pack(self, pack: Path) -> int:
        handle = self._models.get(pack)
        if handle:
            return handle

        lib = self._library()
        error = ctypes.create_string_buffer(ERROR_BUFFER)
        handle = lib.tinyasr_load_file(
            str(pack.resolve()).encode("utf-8"),
            str(self.vad_path.resolve()).encode("utf-8"),
            error,
            ERROR_BUFFER,
        )
        if not handle:
            raise SttError(
                error.value.decode("utf-8", errors="replace")
                or f"TinyASR could not load {pack.name}."
            )
        if self.threads > 1:
            lib.tinyasr_set_threads(handle, self.threads)
        self._models[pack] = handle
        return handle

    # --- recognition -------------------------------------------------------

    def transcribe(self, samples: np.ndarray, language: str) -> Transcript:
        pack = self._pack_for(language)
        if pack is None:
            raise UnknownLanguageError(
                f"No installed TinyASR pack covers language '{language}'."
            )

        lib = self._library()
        models = self._load_pack(pack)
        # the library takes exactly one code, in the spelling the pack uses
        code = next(
            (
                item
                for item in self._pack_languages(pack)
                if item.lower() == language.strip().lower()
            ),
            language.strip(),
        )

        error = ctypes.create_string_buffer(ERROR_BUFFER)
        handle = lib.tinyasr_file_new(
            models, code.encode("utf-8"), self.beam, error, ERROR_BUFFER
        )
        if not handle:
            raise SttError(
                error.value.decode("utf-8", errors="replace")
                or "TinyASR could not start a transcription."
            )

        audio = np.ascontiguousarray(samples, dtype=np.float32)
        segments: list[Segment] = []
        try:
            for start in range(0, len(audio), PUSH_FRAMES):
                chunk = audio[start : start + PUSH_FRAMES]
                lib.tinyasr_file_push(
                    handle,
                    chunk.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                    len(chunk),
                )
                segments.extend(self._drain(lib, handle))
            lib.tinyasr_file_finish(handle)
            segments.extend(self._drain(lib, handle))
        finally:
            lib.tinyasr_file_free(handle)

        return Transcript(
            text=self._join(segments),
            language=code,
            duration=len(audio) / STT_SAMPLE_RATE,
            segments=segments,
        )

    @staticmethod
    def _drain(lib: ctypes.CDLL, handle: int) -> list[Segment]:
        segments: list[Segment] = []
        while True:
            raw = lib.tinyasr_file_next(handle)
            if not raw:
                return segments
            payload = json.loads(raw.decode("utf-8"))
            for item in payload:
                segments.append(
                    Segment(
                        text=item.get("text", ""),
                        start=float(item.get("start", 0.0)),
                        end=float(item.get("end", 0.0)),
                    )
                )

    @staticmethod
    def _join(segments: list[Segment]) -> str:
        """TinyASR returns words (punctuation attached); paragraph marks stand alone."""
        text = " ".join(segment.text for segment in segments if segment.text)
        return text.replace(" \n", "\n").replace("\n ", "\n").strip()

    # --- lifecycle ---------------------------------------------------------

    def info(self) -> dict:
        return {
            "library": str(self.library_path),
            "library_version": self.library_version,
            "models_dir": str(self.models_dir),
            "threads": self.threads,
            "packs": [pack.name for pack in self.packs()],
            "loaded_packs": [pack.name for pack in self._models],
        }

    def close(self) -> None:
        if self._lib is None:
            return
        for handle in self._models.values():
            self._lib.tinyasr_free(handle)
        self._models.clear()
