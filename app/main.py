import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import (
    BackgroundTasks,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.engines.base import (
    SynthesisOptions,
    TtsError,
    UnknownVoiceError,
    UnsupportedFeatureError,
)
from app.engines.stt_base import (
    AudioReadError,
    SttError,
    SttUnavailableError,
    UnknownLanguageError,
)
from app.stt_engine import SttEngine
from app.tts_engine import TtsEngine


class TtsRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)
    voice: Optional[str] = None
    temperature: Optional[float] = Field(default=None, ge=0.05, le=1.5)
    top_k: Optional[int] = Field(default=None, ge=1, le=200)

    def options(self) -> SynthesisOptions:
        return SynthesisOptions(temperature=self.temperature, top_k=self.top_k)


engine = TtsEngine()
# Speech-to-text stays lazy: the model pack only loads on the first /stt call.
stt = SttEngine()


@asynccontextmanager
async def lifespan(app: FastAPI):
    engine.load()
    try:
        yield
    finally:
        stt.close()


app = FastAPI(
    title="Vietnamese Offline TTS Server",
    description="FastAPI server for offline Vietnamese text-to-speech.",
    version="2.0.0",
    lifespan=lifespan,
)


@app.exception_handler(UnknownVoiceError)
def _unknown_voice(request: Request, exc: UnknownVoiceError) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={
            "detail": str(exc),
            "available_voices": [voice.id for voice in engine.list_voices()],
        },
    )


@app.exception_handler(UnsupportedFeatureError)
def _unsupported(request: Request, exc: UnsupportedFeatureError) -> JSONResponse:
    return JSONResponse(status_code=501, content={"detail": str(exc)})


@app.exception_handler(TtsError)
def _tts_error(request: Request, exc: TtsError) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": str(exc)})


@app.exception_handler(SttUnavailableError)
def _stt_unavailable(request: Request, exc: SttUnavailableError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(UnknownLanguageError)
def _unknown_language(request: Request, exc: UnknownLanguageError) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={
            "detail": str(exc),
            "available_languages": [item.code for item in stt.list_languages()],
        },
    )


@app.exception_handler(AudioReadError)
def _audio_read_error(request: Request, exc: AudioReadError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(SttError)
def _stt_error(request: Request, exc: SttError) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": str(exc)})


@app.get("/health")
def health():
    return {
        "status": "ok",
        "model_loaded": engine.is_loaded,
        "backend": engine.backend,
        "model_name": engine.model_name,
        "sample_rate": engine.sample_rate,
        "default_voice": engine.default_voice() if engine.is_loaded else None,
        "voice_count": len(engine.list_voices()) if engine.is_loaded else 0,
        "supports_streaming": engine.supports_streaming,
        "supports_cloning": engine.supports_cloning,
    }


@app.get("/voices")
def voices():
    return {
        "default_voice": engine.default_voice(),
        "voices": [
            {"id": voice.id, "label": voice.label, "source": voice.source}
            for voice in engine.list_voices()
        ],
    }


class DefaultVoiceRequest(BaseModel):
    voice: str = Field(..., min_length=1)


@app.put("/voices/default")
def set_default_voice(request: DefaultVoiceRequest):
    """Server-wide default: what `POST /tts` uses when the body omits `voice`."""
    return {"default_voice": engine.set_default_voice(request.voice.strip())}


@app.get("/voices/{voice_id}/sample")
def voice_sample(voice_id: str):
    path = engine.voice_sample(voice_id)
    return FileResponse(path=path, media_type="audio/wav", filename=f"{voice_id}.wav")


@app.post("/tts")
def synthesize(request: TtsRequest, background_tasks: BackgroundTasks):
    text = request.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Text must not be empty.")

    output_path = engine.synthesize(text, request.voice, request.options())
    background_tasks.add_task(output_path.unlink, missing_ok=True)

    return FileResponse(
        path=output_path,
        media_type="audio/wav",
        filename="tts.wav",
    )


@app.post("/tts/stream")
def synthesize_stream(
    request: TtsRequest,
    audio_format: str = Query(
        default="wav", alias="format", pattern="^(wav|pcm)$"
    ),
):
    text = request.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Text must not be empty.")

    chunks = engine.stream(text, request.voice, request.options(), container=audio_format)
    media_type = "audio/wav" if audio_format == "wav" else "audio/L16"
    return StreamingResponse(
        chunks,
        media_type=media_type,
        headers={
            "X-Sample-Rate": str(engine.sample_rate),
            "X-Audio-Format": "pcm_s16le",
            "X-Channels": "1",
            "Cache-Control": "no-store",
        },
    )


@app.post("/voices/clone")
def clone_voice(name: str = Form(...), file: UploadFile = File(...)):
    voice_name = name.strip()
    if not voice_name:
        raise HTTPException(status_code=400, detail="Voice name must not be empty.")
    if "/" in voice_name or "\\" in voice_name:
        raise HTTPException(status_code=400, detail="Voice name must not contain slashes.")

    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".wav", ".mp3", ".flac", ".ogg", ".m4a"}:
        raise HTTPException(
            status_code=400,
            detail="Reference audio must be .wav, .mp3, .flac, .ogg or .m4a.",
        )

    handle = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    upload_path = Path(handle.name)
    handle.write(file.file.read())
    handle.close()

    try:
        voice = engine.add_voice(voice_name, upload_path)
    finally:
        upload_path.unlink(missing_ok=True)

    return {"id": voice.id, "label": voice.label, "source": voice.source}


# --- speech to text (TinyASR) ---------------------------------------------


@app.get("/stt/status")
def stt_status():
    return stt.status()


@app.get("/stt/languages")
def stt_languages():
    return {
        "default_language": stt.default_language(),
        "languages": [
            {"code": item.code, "label": item.label, "model": item.model}
            for item in stt.list_languages()
        ],
    }


class DefaultLanguageRequest(BaseModel):
    language: str = Field(..., min_length=1)


@app.put("/stt/language")
def set_default_language(request: DefaultLanguageRequest):
    """Server-wide default: what `POST /stt` uses when the form omits `language`."""
    return {"default_language": stt.set_default_language(request.language.strip())}


# Plain `def`, so recognition runs in a worker thread: as `async def` it would freeze
# every other request (even /health) until it finished.
@app.post("/stt")
def transcribe(
    file: UploadFile = File(...),
    language: Optional[str] = Form(default=None),
    segments: bool = Form(default=False),
):
    from app.audio_io import SUPPORTED_SUFFIXES

    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail="Audio must be one of: "
            + ", ".join(sorted(SUPPORTED_SUFFIXES))
            + ".",
        )

    payload = file.file.read()
    if not payload:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")

    handle = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    upload_path = Path(handle.name)
    handle.write(payload)
    handle.close()

    started = time.perf_counter()
    try:
        transcript = stt.transcribe_file(upload_path, language)
    finally:
        upload_path.unlink(missing_ok=True)
    elapsed = time.perf_counter() - started

    body = {
        "text": transcript.text,
        "language": transcript.language,
        "duration": round(transcript.duration, 3),
        "elapsed": round(elapsed, 3),
    }
    if segments:
        body["segments"] = [
            {
                "text": item.text,
                "start": round(item.start, 3),
                "end": round(item.end, 3),
            }
            for item in transcript.segments
        ]
    return body
