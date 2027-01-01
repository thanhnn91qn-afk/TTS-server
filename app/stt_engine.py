import json
import os
from pathlib import Path
from threading import RLock
from typing import Optional

from app.engines.stt_base import (
    SttBackend,
    SttLanguage,
    SttUnavailableError,
    Transcript,
    UnknownLanguageError,
)

CONFIGURED_LANGUAGE = os.getenv("STT_LANGUAGE", "vi").strip() or "vi"


class SttEngine:
    """Speech-to-text facade: TinyASR by default, Vietnamese by default."""

    def __init__(self, backend: Optional[SttBackend] = None) -> None:
        if backend is None:
            from app.engines.tinyasr_backend import TinyAsrBackend

            backend = TinyAsrBackend()
        self._backend = backend
        self.settings_path = (
            Path(os.getenv("TINYASR_MODELS_DIR", "models/tinyasr")) / "settings.json"
        )
        self._language_override: Optional[str] = None
        self._lock = RLock()
        self._settings_loaded = False

    # --- state -------------------------------------------------------------

    @property
    def backend(self) -> str:
        return self._backend.name

    def unavailable_reason(self) -> Optional[str]:
        return self._backend.unavailable_reason()

    @property
    def is_available(self) -> bool:
        return self.unavailable_reason() is None

    def status(self) -> dict:
        reason = self.unavailable_reason()
        languages = self.list_languages() if reason is None else []
        return {
            "available": reason is None,
            "reason": reason,
            "backend": self._backend.name,
            "default_language": self.default_language(),
            "languages": [
                {"code": item.code, "label": item.label, "model": item.model}
                for item in languages
            ],
            **self._backend.info(),
        }

    # --- languages -----------------------------------------------------------

    def list_languages(self) -> list[SttLanguage]:
        if not self.is_available:
            return []
        return self._backend.list_languages()

    def default_language(self) -> Optional[str]:
        """Language used when a request omits one: the saved choice, else Vietnamese."""
        self._load_settings()
        codes = {item.code.lower(): item.code for item in self.list_languages()}
        if not codes:
            return self._language_override or CONFIGURED_LANGUAGE
        for candidate in (self._language_override, CONFIGURED_LANGUAGE):
            if candidate and candidate.lower() in codes:
                return codes[candidate.lower()]
        return next(iter(codes.values()))

    def set_default_language(self, language: str) -> str:
        reason = self.unavailable_reason()
        if reason is not None:
            raise SttUnavailableError(reason)

        codes = {item.code.lower(): item.code for item in self.list_languages()}
        resolved = codes.get(language.strip().lower())
        if resolved is None:
            raise UnknownLanguageError(
                f"No installed TinyASR pack covers language '{language}'."
            )

        self._language_override = resolved
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(
            json.dumps({"default_language": resolved}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return resolved

    def _load_settings(self) -> None:
        if self._settings_loaded:
            return
        self._settings_loaded = True
        if not self.settings_path.exists():
            return
        try:
            saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Could not read {self.settings_path}: {exc}", flush=True)
            return
        self._language_override = saved.get("default_language") or None

    # --- recognition ---------------------------------------------------------

    def transcribe_file(self, path: Path, language: Optional[str] = None) -> Transcript:
        from app.audio_io import read_mono_16k

        reason = self.unavailable_reason()
        if reason is not None:
            raise SttUnavailableError(reason)

        resolved = (language or "").strip() or self.default_language() or ""
        samples = read_mono_16k(path)
        with self._lock:  # tinyasr objects are not thread-safe
            return self._backend.transcribe(samples, resolved)

    def close(self) -> None:
        with self._lock:
            self._backend.close()
