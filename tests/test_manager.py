import gc
import sys
import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop app")


@pytest.fixture
def run_key():
    """A throwaway registry key, so tests never touch the real startup list."""
    import winreg

    path = rf"Software\TTS-Manager-Test-{uuid.uuid4().hex}"
    yield path
    for sub in (rf"{path}\Run", rf"{path}\Approved", path):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
        except FileNotFoundError:
            pass


@pytest.fixture
def autostart(monkeypatch, run_key):
    from manager import autostart as module

    monkeypatch.setattr(module, "RUN_KEY", rf"{run_key}\Run")
    monkeypatch.setattr(module, "APPROVED_KEY", rf"{run_key}\Approved")
    return module


# --- start with Windows ---------------------------------------------------


def test_autostart_is_off_by_default(autostart):
    assert autostart.is_enabled() is False


def test_autostart_on_then_off(autostart):
    autostart.set_enabled(True)
    assert autostart.is_enabled() is True
    autostart.set_enabled(False)
    assert autostart.is_enabled() is False
    autostart.set_enabled(False)  # switching off twice is not an error


def test_autostart_command_is_quoted_and_minimized(autostart, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"E:\DU AN\TTS-server\TTS-Manager.exe")
    assert autostart.command() == r'"E:\DU AN\TTS-server\TTS-Manager.exe" --minimized'


def test_autostart_is_off_when_it_points_to_another_folder(autostart, monkeypatch):
    autostart.set_enabled(True)
    monkeypatch.setattr(autostart, "command", lambda: r'"D:\moved\TTS-Manager.exe" --minimized')
    assert autostart.is_enabled() is False


def test_autostart_sees_and_clears_task_manager_block(autostart):
    import winreg

    autostart.set_enabled(True)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, autostart.APPROVED_KEY) as key:
        winreg.SetValueEx(key, autostart.VALUE_NAME, 0, winreg.REG_BINARY, b"\x03" + b"\0" * 11)
    assert autostart.is_enabled() is False
    autostart.set_enabled(True)
    assert autostart.is_enabled() is True


def test_second_instance_is_detected():
    from manager.single_instance import acquire

    name = f"TTS-Manager-Test-{uuid.uuid4().hex}"
    assert acquire(name) is True
    assert acquire(name) is False


# --- log pane -------------------------------------------------------------


def test_read_tail_reads_only_the_end(tmp_path):
    from manager.app_ui import read_tail

    path = tmp_path / "big.log"
    path.write_text("\n".join(f"dòng {i}" for i in range(50_000)), encoding="utf-8")
    lines = read_tail(path, 60)
    assert len(lines) == 60
    assert lines[-1] == "dòng 49999"


def test_read_tail_missing_file(tmp_path):
    from manager.app_ui import read_tail

    assert read_tail(tmp_path / "nope.log", 60) == []


# --- window ---------------------------------------------------------------


def test_window_survives_a_dead_server(monkeypatch):
    """Hints must show, messages must stay, and log timers must not pile up."""
    from manager import app_ui

    monkeypatch.setattr(app_ui.TtsManagerUi, "ensure_server_running", lambda self: None)
    monkeypatch.setattr(app_ui, "LOG_INTERVAL_MS", 50)
    ui = app_ui.TtsManagerUi(minimized=True)
    ui.client.base_url = "http://127.0.0.1:9"  # nothing listens here
    ui.client.timeout = 3
    ticks = []
    original = ui.update_logs
    monkeypatch.setattr(ui, "update_logs", lambda: (ticks.append(1), original()))
    errors = []
    ui.root.report_callback_exception = lambda *args: errors.append(args[1])
    seen = {}

    def start():
        ui.append_log("\nthông báo của app\n")
        for _ in range(5):
            ui.finish_action("xong")
        ui.reload_voices()
        ui.reload_languages()
        ticks.clear()
        ui.root.after(1000, lambda: seen.update(ticks=len(ticks)))
        ui.root.after(5500, finish)

    def finish():
        seen.update(
            state=ui.root.state(),
            voice=ui.voice_var.get(),
            language=ui.language_var.get(),
            log=ui.log_text.get("1.0", "end"),
        )
        ui.on_close(stop_server=False)

    ui.root.after(10, start)
    ui.run()
    hints = (ui.NO_VOICES_HINT, ui.SERVER_DOWN_HINT)
    # Tk objects must be freed on this thread, not by a later test's worker thread.
    del ui, original
    monkeypatch.undo()
    start = finish = None
    gc.collect()

    assert errors == []
    assert seen["state"] == "iconic"
    assert (seen["voice"], seen["language"]) == hints
    assert "thông báo của app" in seen["log"]
    assert seen["ticks"] <= 25  # one 50 ms timer, not six


# --- API stays responsive -------------------------------------------------


def test_api_answers_while_transcribing(client, stt_backend, tmp_path):
    from tests.conftest import write_silent_wav

    started, release = threading.Event(), threading.Event()
    original = stt_backend.transcribe

    def slow(samples, language):
        started.set()
        release.wait(5)
        return original(samples, language)

    stt_backend.transcribe = slow
    wav = write_silent_wav(tmp_path / "a.wav").read_bytes()
    result = {}
    with TestClient(client.app) as live:  # one event loop shared by both requests
        worker = threading.Thread(
            target=lambda: result.update(
                live.post("/stt", files={"file": ("a.wav", wav)}).json()
            )
        )
        worker.start()
        assert started.wait(5)
        begin = time.perf_counter()
        assert live.get("/health").status_code == 200
        latency = time.perf_counter() - begin
        release.set()
        worker.join()
    assert latency < 1
    assert result["text"] == "xin chào"
