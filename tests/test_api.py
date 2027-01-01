"""API contract tests. The first one guards backwards compatibility."""


def test_tts_with_only_text_still_works(client, fake_backend):
    """The original contract: POST /tts {"text": ...} -> audio/wav."""
    response = client.post("/tts", json={"text": "Xin chào Việt Nam"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert response.content.startswith(b"RIFF")

    text, voice, options = fake_backend.synthesize_calls[0]
    assert text == "Xin chào Việt Nam"
    assert voice == "Adam"  # the server default, since the body named no voice
    assert options.temperature is None and options.top_k is None


def test_health_keeps_original_fields(client):
    body = client.get("/health").json()

    assert body["status"] == "ok"
    assert body["model_loaded"] is True
    assert body["backend"] == "fake"
    assert body["model_name"] == "fake-model"
    # new fields
    assert body["sample_rate"] == 48000
    assert body["default_voice"] == "Adam"
    assert body["voice_count"] == 2


def test_tts_forwards_voice_and_parameters(client, fake_backend):
    response = client.post(
        "/tts",
        json={"text": "Chào bạn", "voice": "Trúc Ly", "temperature": 0.6, "top_k": 15},
    )

    assert response.status_code == 200
    text, voice, options = fake_backend.synthesize_calls[0]
    assert (text, voice) == ("Chào bạn", "Trúc Ly")
    assert options.temperature == 0.6
    assert options.top_k == 15


def test_tts_rejects_unknown_voice_and_lists_the_valid_ones(client):
    response = client.post("/tts", json={"text": "Chào", "voice": "Không Có"})

    assert response.status_code == 404
    assert response.json()["available_voices"] == ["Adam", "Trúc Ly"]


def test_tts_rejects_blank_text(client):
    assert client.post("/tts", json={"text": "   "}).status_code == 400


def test_tts_rejects_out_of_range_parameters(client):
    assert client.post("/tts", json={"text": "a", "temperature": 9}).status_code == 422
    assert client.post("/tts", json={"text": "a", "top_k": 0}).status_code == 422


def test_voices_lists_id_label_and_source(client):
    body = client.get("/voices").json()

    assert body["default_voice"] == "Adam"
    assert body["voices"][0] == {
        "id": "Adam",
        "label": "Adam (nam miền Nam)",
        "source": "preset",
    }


def test_setting_the_default_voice_changes_what_bare_tts_calls_get(client, fake_backend):
    assert client.get("/voices").json()["default_voice"] == "Adam"

    response = client.put("/voices/default", json={"voice": "Trúc Ly"})
    assert response.status_code == 200
    assert response.json() == {"default_voice": "Trúc Ly"}

    client.post("/tts", json={"text": "Chào"})

    assert fake_backend.synthesize_calls[0][1] == "Trúc Ly"
    assert client.get("/voices").json()["default_voice"] == "Trúc Ly"
    assert client.get("/health").json()["default_voice"] == "Trúc Ly"


def test_setting_an_unknown_default_voice_is_rejected(client, fake_backend):
    assert client.put("/voices/default", json={"voice": "Không Có"}).status_code == 404

    client.post("/tts", json={"text": "Chào"})
    assert fake_backend.synthesize_calls[0][1] == "Adam"


def test_voice_sample_is_generated_once_then_cached(client, fake_backend):
    first = client.get("/voices/Adam/sample")
    second = client.get("/voices/Adam/sample")

    assert first.status_code == second.status_code == 200
    assert first.content.startswith(b"RIFF")
    assert len(fake_backend.synthesize_calls) == 1


def test_voice_sample_of_unknown_voice_is_404(client):
    assert client.get("/voices/Khong%20Co/sample").status_code == 404


def test_stream_pcm_returns_raw_frames(client, fake_backend):
    response = client.post("/tts/stream?format=pcm", json={"text": "Chào", "voice": "Adam"})

    assert response.status_code == 200
    assert response.headers["x-sample-rate"] == "48000"
    assert response.content == b"\x01\x00" * 300
    assert fake_backend.stream_calls[0][1] == "Adam"


def test_stream_wav_prefixes_a_riff_header(client):
    response = client.post("/tts/stream", json={"text": "Chào"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert response.content[:4] == b"RIFF"
    assert response.content[8:12] == b"WAVE"
    assert len(response.content) == 44 + 600


def test_clone_registers_a_new_voice(client, tmp_path):
    from tests.conftest import write_silent_wav

    sample = write_silent_wav(tmp_path / "ref.wav")
    response = client.post(
        "/voices/clone",
        data={"name": "Giọng của tôi"},
        files={"file": ("ref.wav", sample.read_bytes(), "audio/wav")},
    )

    assert response.status_code == 200
    assert response.json() == {
        "id": "Giọng của tôi",
        "label": "Giọng của tôi",
        "source": "custom",
    }
    assert "Giọng của tôi" in [v["id"] for v in client.get("/voices").json()["voices"]]


def test_clone_rejects_a_non_audio_file(client):
    response = client.post(
        "/voices/clone",
        data={"name": "Test"},
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )

    assert response.status_code == 400


def test_clone_rejects_an_empty_name(client, tmp_path):
    from tests.conftest import write_silent_wav

    sample = write_silent_wav(tmp_path / "ref.wav")
    response = client.post(
        "/voices/clone",
        data={"name": "  "},
        files={"file": ("ref.wav", sample.read_bytes(), "audio/wav")},
    )

    assert response.status_code == 400


def test_server_listens_on_both_loopbacks():
    """`localhost` is ::1 first on Windows; IPv4-only costs callers 2 s per request."""
    import socket

    from app.serve import open_sockets

    with socket.create_server(("0.0.0.0", 0)) as probe:
        port = probe.getsockname()[1]
    sockets = open_sockets(port)
    try:
        addresses = [item.getsockname()[0] for item in sockets]
        assert addresses[0] == "0.0.0.0"
        assert addresses[1:] in (["::1"], [])
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
    finally:
        for item in sockets:
            item.close()
