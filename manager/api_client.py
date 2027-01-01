import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Iterator, Optional


class ApiError(RuntimeError):
    """The TTS server answered with an error, or could not be reached."""


def _describe(exc: urllib.error.HTTPError) -> str:
    body = exc.read().decode("utf-8", errors="replace")
    try:
        payload = json.loads(body)
        detail = payload.get("detail", body)
        available = payload.get("available_voices") or payload.get("available_languages")
        if available:
            detail = f"{detail} Available: {', '.join(available)}"
        return f"{exc.code} {detail}"
    except json.JSONDecodeError:
        return f"{exc.code} {body}"


class TtsApiClient:
    """Thin urllib client for the TTS server; no third-party dependency."""

    def __init__(self, base_url: str = "http://127.0.0.1:8000", timeout: int = 300) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    # --- plumbing ----------------------------------------------------------

    def _request(
        self,
        path: str,
        *,
        data: Optional[bytes] = None,
        headers: Optional[dict[str, str]] = None,
        method: str = "GET",
        timeout: Optional[int] = None,
    ) -> Any:
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=headers or {},
            method=method,
        )
        try:
            return urllib.request.urlopen(request, timeout=timeout or self.timeout)
        except urllib.error.HTTPError as exc:
            raise ApiError(_describe(exc)) from exc
        except urllib.error.URLError as exc:
            raise ApiError(f"Cannot reach {self.base_url}: {exc.reason}") from exc

    def _json_post(self, path: str, payload: dict[str, Any], timeout: Optional[int] = None) -> Any:
        return self._request(
            path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
            timeout=timeout,
        )

    @staticmethod
    def _payload(
        text: str, voice: Optional[str], temperature: Optional[float], top_k: Optional[int]
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"text": text}
        if voice:
            payload["voice"] = voice
        if temperature is not None:
            payload["temperature"] = temperature
        if top_k is not None:
            payload["top_k"] = top_k
        return payload

    # --- endpoints ---------------------------------------------------------

    def health(self) -> dict[str, Any]:
        with self._request("/health", timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def voices(self) -> dict[str, Any]:
        with self._request("/voices", timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))

    def set_default_voice(self, voice_id: str) -> dict[str, Any]:
        with self._request(
            "/voices/default",
            data=json.dumps({"voice": voice_id}).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="PUT",
            timeout=15,
        ) as response:
            return json.loads(response.read().decode("utf-8"))

    def sample(self, voice_id: str) -> bytes:
        quoted = urllib.parse.quote(voice_id, safe="")
        with self._request(f"/voices/{quoted}/sample") as response:
            return response.read()

    def tts(
        self,
        text: str,
        voice: Optional[str] = None,
        temperature: Optional[float] = None,
        top_k: Optional[int] = None,
    ) -> bytes:
        with self._json_post("/tts", self._payload(text, voice, temperature, top_k)) as response:
            return response.read()

    def stream(
        self,
        text: str,
        voice: Optional[str] = None,
        temperature: Optional[float] = None,
        top_k: Optional[int] = None,
        chunk_size: int = 4096,
    ) -> tuple[int, Iterator[bytes]]:
        """Returns (sample_rate, chunk iterator of raw PCM s16le mono)."""
        response = self._json_post(
            "/tts/stream?format=pcm", self._payload(text, voice, temperature, top_k)
        )
        sample_rate = int(response.headers.get("X-Sample-Rate", "48000"))

        def chunks() -> Iterator[bytes]:
            try:
                while True:
                    data = response.read(chunk_size)
                    if not data:
                        return
                    yield data
            finally:
                response.close()

        return sample_rate, chunks()

    def clone(self, name: str, audio_path: Path) -> dict[str, Any]:
        return self._upload("/voices/clone", {"name": name}, Path(audio_path))

    # --- speech to text ----------------------------------------------------

    def stt_status(self) -> dict[str, Any]:
        with self._request("/stt/status", timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))

    def stt_languages(self) -> dict[str, Any]:
        with self._request("/stt/languages", timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))

    def set_default_language(self, language: str) -> dict[str, Any]:
        with self._request(
            "/stt/language",
            data=json.dumps({"language": language}).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="PUT",
            timeout=15,
        ) as response:
            return json.loads(response.read().decode("utf-8"))

    def transcribe(
        self,
        audio_path: Path,
        language: Optional[str] = None,
        segments: bool = False,
    ) -> dict[str, Any]:
        fields: dict[str, str] = {"segments": "true" if segments else "false"}
        if language:
            fields["language"] = language
        return self._upload("/stt", fields, Path(audio_path))

    # --- multipart ---------------------------------------------------------

    def _upload(self, path: str, fields: dict[str, str], file_path: Path) -> Any:
        boundary = uuid.uuid4().hex
        parts: list[bytes] = []
        for name, value in fields.items():
            parts += [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"),
                value.encode("utf-8"),
                b"\r\n",
            ]
        parts += [
            f"--{boundary}\r\n".encode(),
            (
                f'Content-Disposition: form-data; name="file"; filename="{file_path.name}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8"),
            file_path.read_bytes(),
            f"\r\n--{boundary}--\r\n".encode(),
        ]

        with self._request(
            path,
            data=b"".join(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        ) as response:
            return json.loads(response.read().decode("utf-8"))
