import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import webbrowser
from collections import deque
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from manager import autostart, single_instance
from manager.api_client import ApiError, TtsApiClient
from manager.paths import project_root
from manager.player import AudioPlayer
from manager.recorder import Recorder, RecorderUnavailable

ROOT = project_root()
SCRIPTS = ROOT / "scripts"
LOG_DIR = ROOT / "logs"
OUT_LOG = LOG_DIR / "server.out.log"
ERR_LOG = LOG_DIR / "server.err.log"
PORT = 8000
# Not "localhost": Windows tries IPv6 first and loses 2 seconds on every call.
BASE_URL = f"http://127.0.0.1:{PORT}"
WINDOW_TITLE = "Vietnamese TTS + STT Server Manager"
LOG_INTERVAL_MS = 3000
START_TIMEOUT = 180  # the first start downloads the model

PARAM_PRESETS = {
    "Ổn định": (0.60, 15),
    "Tự nhiên": (0.80, 25),
    "Biểu cảm": (1.00, 40),
}
DEFAULT_TEXT = "Xin chào Việt Nam. Đây là máy chủ đọc văn bản tiếng Việt chạy hoàn toàn ngoại tuyến."
EMOTION_HINT = "Thẻ cảm xúc dùng được trong văn bản: [cười]  [thở dài]  [hắng giọng]"


def read_tail(path: Path, lines: int, max_bytes: int = 32_768) -> list[str]:
    """Last lines of a log, without reading a file that may have grown for weeks."""
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, 2)
            handle.seek(max(0, size - max_bytes))
            data = handle.read()
    except OSError:
        return []
    return data.decode("utf-8", errors="replace").splitlines()[-lines:]


class TtsManagerUi:
    def __init__(self, minimized: bool = False) -> None:
        self.client = TtsApiClient(BASE_URL)
        self.player = AudioPlayer()
        self.recorder = Recorder()
        self.voices: list[dict] = []
        self.label_to_id: dict[str, str] = {}
        self.languages: list[dict] = []
        self.label_to_language: dict[str, str] = {}
        self.last_audio: bytes | None = None
        self._closing = False
        self._starting = False
        self.messages: deque[str] = deque(maxlen=100)
        self._shown_log = ""

        self.root = tk.Tk()
        self.root.title(WINDOW_TITLE)
        self.root.geometry("960x800")
        self.root.minsize(820, 640)

        self.status_text = tk.StringVar(value="Status: checking...")
        self.voice_var = tk.StringVar()
        self.preset_var = tk.StringVar(value="Tự nhiên")
        self.temperature_var = tk.DoubleVar(value=0.80)
        self.top_k_var = tk.IntVar(value=25)
        self.clone_name_var = tk.StringVar()
        self.clone_file_var = tk.StringVar(value="Chưa chọn file")
        self.stt_status_text = tk.StringVar(value="STT: đang kiểm tra...")
        self.language_var = tk.StringVar()
        self.stt_file_var = tk.StringVar(value="Chưa chọn file")
        self.autostart_var = tk.BooleanVar(value=autostart.is_enabled())

        self._build_server_row()
        self._build_tabs()
        self._build_synthesis_frame()
        self._build_params_frame()
        self._build_clone_frame()
        self._build_stt_frame()
        self._build_log_frame()

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        if minimized:
            self.root.iconify()
        self.root.after(200, self.refresh_status)
        self.root.after(400, self.ensure_server_running)
        self.root.after(1000, self.tick_logs)

    # --- startup -----------------------------------------------------------

    def ensure_server_running(self) -> None:
        """Closing the app stops the server, so opening it starts the server back up."""
        if self._starting:
            return
        self._starting = True

        def worker() -> None:
            try:
                start()
            finally:
                self._starting = False

        def start() -> None:
            if not self.server_is_running():
                self.ui_call(
                    lambda: self.status_text.set("Status: server chưa chạy, đang tự bật...")
                )
                try:
                    output = self.powershell("start_server.ps1")
                except Exception as exc:
                    if not self.repair_environment(str(exc)):
                        return
                    try:
                        output = self.powershell("start_server.ps1")
                    except Exception as retry_exc:
                        self.report_start_failure(str(retry_exc))
                        return
                self.ui_call(lambda: self.append_log(output))

                deadline = time.monotonic() + START_TIMEOUT
                while not self.server_is_running():
                    if self._closing:
                        return
                    if time.monotonic() < deadline:
                        time.sleep(0.5)
                        continue
                    self.ui_call(
                        lambda: self.append_log("\nServer chưa phản hồi sau 3 phút.\n")
                    )
                    return

            self.ui_call(self.refresh_status)
            self.ui_call(self.reload_voices)
            self.ui_call(self.reload_languages)

        threading.Thread(target=worker, daemon=True).start()

    def report_start_failure(self, message: str) -> None:
        self.ui_call(lambda: self.append_log(f"\nKhông bật được server: {message}\n"))
        self.ui_call(lambda: self.show_no_voices("server không bật được"))
        self.ui_call(lambda: messagebox.showerror("Không bật được server", message))

    def repair_environment(self, failure: str) -> bool:
        """A .venv copied from another PC cannot run here; offer to rebuild it.

        Returns True when setup finished and starting the server is worth retrying.
        """
        venv_broken = ".venv" in failure or "Virtualenv" in failure
        if not venv_broken:
            self.report_start_failure(failure)
            return False

        self.ui_call(lambda: self.append_log(f"\n{failure}\n"))
        if not self.ask_yes_no(
            "Cài đặt môi trường",
            "Máy này chưa có môi trường Python cho server\n"
            "(thường gặp khi copy dự án từ máy khác).\n\n"
            "Cài đặt tự động ngay bây giờ?\n"
            "Mất vài phút và cần kết nối internet.",
        ):
            self.ui_call(lambda: self.show_no_voices("chưa cài đặt môi trường"))
            return False

        self.ui_call(
            lambda: self.status_text.set("Status: đang cài đặt môi trường, mất vài phút...")
        )
        try:
            output = self.powershell("setup_windows.ps1")
        except Exception as exc:
            self.report_start_failure(f"Cài đặt thất bại: {exc}")
            return False

        self.ui_call(lambda: self.append_log(f"\n--- SETUP ---\n{output[-4000:]}\n"))
        return True

    def ask_yes_no(self, title: str, question: str) -> bool:
        """Ask on the Tk thread from a worker thread, and wait for the answer."""
        answer: dict[str, bool] = {}
        done = threading.Event()

        def ask() -> None:
            answer["value"] = messagebox.askyesno(title, question, default="yes")
            done.set()

        self.ui_call(ask)
        done.wait(timeout=600)
        return answer.get("value", False)

    def ui_call(self, callback) -> None:
        """Run a callback on the Tk thread, unless the window is already going away."""
        if not self._closing:
            self.root.after(0, callback)

    # --- shutdown ----------------------------------------------------------

    def server_is_running(self) -> bool:
        try:
            self.client.health()
            return True
        except Exception:
            return False

    def on_close(self, stop_server: bool | None = None) -> None:
        """Closing the window shuts the TTS server down too."""
        self._closing = True
        self.player.stop()
        self.recorder.cancel()  # release the microphone

        if stop_server is None:
            stop_server = self.server_is_running() and messagebox.askyesno(
                "Thoát",
                "Tắt luôn server TTS?\n\n"
                "Chọn No nếu bạn muốn giữ server chạy để ứng dụng khác gọi API.",
                default="yes",
            )

        if stop_server:
            try:
                self.powershell("stop_server.ps1")
            except Exception as exc:
                messagebox.showerror("Không tắt được server", str(exc))

        self.root.destroy()

    # --- layout ------------------------------------------------------------

    def _build_server_row(self) -> None:
        ttk.Label(self.root, textvariable=self.status_text, anchor="w").pack(
            fill="x", padx=10, pady=(10, 4)
        )

        row = ttk.Frame(self.root)
        row.pack(fill="x", padx=10, pady=4)

        self.start_button = ttk.Button(row, text="Bật server", command=self.start_server, width=14)
        self.stop_button = ttk.Button(row, text="Tắt server", command=self.stop_server, width=14)
        self.status_button = ttk.Button(row, text="Làm mới", command=self.refresh_all, width=14)
        self.docs_button = ttk.Button(
            row, text="API Docs", width=14, command=lambda: webbrowser.open(f"{BASE_URL}/docs")
        )
        for button in (self.start_button, self.stop_button, self.status_button, self.docs_button):
            button.pack(side="left", padx=(0, 6))
        ttk.Checkbutton(
            row,
            text="Khởi động cùng Windows",
            variable=self.autostart_var,
            command=self.toggle_autostart,
        ).pack(side="right")

    def toggle_autostart(self) -> None:
        enabled = self.autostart_var.get()
        try:
            autostart.set_enabled(enabled)
        except OSError as exc:
            messagebox.showerror("Không đổi được", f"Windows không cho ghi: {exc}")
        self.autostart_var.set(autostart.is_enabled())
        if self.autostart_var.get():
            self.append_log(
                "\nĐã bật: đăng nhập Windows là app tự mở (thu nhỏ) và tự bật server.\n"
            )
        elif not enabled:
            self.append_log("\nĐã tắt khởi động cùng Windows.\n")

    def _build_tabs(self) -> None:
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="x", padx=10, pady=(8, 0))
        self.tts_tab = ttk.Frame(self.notebook)
        self.stt_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.tts_tab, text="  Đọc văn bản (TTS)  ")
        self.notebook.add(self.stt_tab, text="  Nhận dạng giọng nói (STT)  ")

    def _build_synthesis_frame(self) -> None:
        frame = ttk.LabelFrame(self.tts_tab, text="Sinh giọng nói")
        frame.pack(fill="x", padx=10, pady=(8, 4))

        self.text_input = tk.Text(frame, height=4, wrap="word")
        self.text_input.insert("1.0", DEFAULT_TEXT)
        self.text_input.pack(fill="x", padx=8, pady=(8, 2))
        ttk.Label(frame, text=EMOTION_HINT, foreground="#666").pack(anchor="w", padx=8)

        voice_row = ttk.Frame(frame)
        voice_row.pack(fill="x", padx=8, pady=6)
        ttk.Label(voice_row, text="Giọng đọc:").pack(side="left")
        self.voice_box = ttk.Combobox(
            voice_row, textvariable=self.voice_var, state="readonly", width=38
        )
        self.voice_box.pack(side="left", padx=6)
        ttk.Button(voice_row, text="Tải lại", width=10, command=self.reload_voices).pack(side="left")
        ttk.Button(
            voice_row, text="▶ Nghe thử giọng", width=18, command=self.preview_voice
        ).pack(side="left", padx=6)
        ttk.Button(
            voice_row,
            text="Đặt làm mặc định cho API",
            width=24,
            command=self.set_default_voice,
        ).pack(side="left")

        action_row = ttk.Frame(frame)
        action_row.pack(fill="x", padx=8, pady=(0, 8))
        self.speak_button = ttk.Button(action_row, text="Đọc", width=14, command=self.speak)
        self.stream_button = ttk.Button(
            action_row, text="Đọc streaming", width=16, command=self.speak_stream
        )
        self.save_button = ttk.Button(action_row, text="Lưu WAV…", width=14, command=self.save_wav)
        self.stop_audio_button = ttk.Button(
            action_row, text="Dừng phát", width=12, command=self.player.stop
        )
        for button in (self.speak_button, self.stream_button, self.save_button, self.stop_audio_button):
            button.pack(side="left", padx=(0, 6))

    def _build_params_frame(self) -> None:
        frame = ttk.LabelFrame(self.tts_tab, text="Tham số giọng đọc")
        frame.pack(fill="x", padx=10, pady=4)

        row = ttk.Frame(frame)
        row.pack(fill="x", padx=8, pady=8)

        ttk.Label(row, text="Cấu hình sẵn:").pack(side="left")
        preset_box = ttk.Combobox(
            row,
            textvariable=self.preset_var,
            state="readonly",
            width=14,
            values=list(PARAM_PRESETS) + ["Tùy chỉnh"],
        )
        preset_box.pack(side="left", padx=(6, 16))
        preset_box.bind("<<ComboboxSelected>>", self.apply_preset)

        ttk.Label(row, text="temperature").pack(side="left")
        self.temperature_label = ttk.Label(row, text="0.80", width=5)
        ttk.Scale(
            row,
            from_=0.05,
            to=1.20,
            variable=self.temperature_var,
            command=self.on_slider_change,
            length=180,
        ).pack(side="left", padx=6)
        self.temperature_label.pack(side="left", padx=(0, 16))

        ttk.Label(row, text="top_k").pack(side="left")
        self.top_k_label = ttk.Label(row, text="25", width=4)
        ttk.Scale(
            row,
            from_=1,
            to=150,
            variable=self.top_k_var,
            command=self.on_slider_change,
            length=160,
        ).pack(side="left", padx=6)
        self.top_k_label.pack(side="left")

    def _build_clone_frame(self) -> None:
        frame = ttk.LabelFrame(self.tts_tab, text="Clone giọng từ file âm thanh (3-8 giây)")
        frame.pack(fill="x", padx=10, pady=(4, 10))

        row = ttk.Frame(frame)
        row.pack(fill="x", padx=8, pady=8)

        ttk.Label(row, text="Tên giọng:").pack(side="left")
        ttk.Entry(row, textvariable=self.clone_name_var, width=22).pack(side="left", padx=6)
        ttk.Button(row, text="Chọn file…", width=12, command=self.pick_clone_file).pack(side="left")
        ttk.Label(row, textvariable=self.clone_file_var, foreground="#666").pack(
            side="left", padx=8
        )
        ttk.Button(row, text="Thêm giọng", width=14, command=self.clone_voice).pack(
            side="right"
        )

    # --- speech to text layout ---------------------------------------------

    def _build_stt_frame(self) -> None:
        status_row = ttk.Frame(self.stt_tab)
        status_row.pack(fill="x", padx=10, pady=(10, 4))
        ttk.Label(status_row, textvariable=self.stt_status_text, anchor="w").pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(status_row, text="Làm mới", width=12, command=self.reload_languages).pack(
            side="left", padx=(6, 0)
        )
        self.stt_setup_button = ttk.Button(
            status_row, text="Cài đặt TinyASR", width=18, command=self.install_stt
        )
        self.stt_setup_button.pack(side="left", padx=(6, 0))

        language_frame = ttk.LabelFrame(self.stt_tab, text="Ngôn ngữ nhận dạng")
        language_frame.pack(fill="x", padx=10, pady=4)
        language_row = ttk.Frame(language_frame)
        language_row.pack(fill="x", padx=8, pady=8)
        ttk.Label(language_row, text="Ngôn ngữ:").pack(side="left")
        self.language_box = ttk.Combobox(
            language_row, textvariable=self.language_var, state="readonly", width=30
        )
        self.language_box.pack(side="left", padx=6)
        ttk.Button(
            language_row,
            text="Đặt làm mặc định cho API",
            width=24,
            command=self.set_default_language,
        ).pack(side="left", padx=(0, 6))
        ttk.Label(
            language_row,
            text="★ = ngôn ngữ POST /stt dùng khi không gửi 'language'",
            foreground="#666",
        ).pack(side="left")

        source_frame = ttk.LabelFrame(self.stt_tab, text="Nguồn âm thanh")
        source_frame.pack(fill="x", padx=10, pady=4)

        file_row = ttk.Frame(source_frame)
        file_row.pack(fill="x", padx=8, pady=(8, 2))
        ttk.Button(file_row, text="Chọn file…", width=12, command=self.pick_stt_file).pack(
            side="left"
        )
        ttk.Label(file_row, textvariable=self.stt_file_var, foreground="#666").pack(
            side="left", padx=8
        )
        self.transcribe_button = ttk.Button(
            file_row, text="Chuyển thành văn bản", width=22, command=self.transcribe_file
        )
        self.transcribe_button.pack(side="right")

        mic_row = ttk.Frame(source_frame)
        mic_row.pack(fill="x", padx=8, pady=(2, 8))
        self.record_button = ttk.Button(
            mic_row, text="● Ghi âm từ micro", width=22, command=self.toggle_recording
        )
        self.record_button.pack(side="left")
        if not self.recorder.available:
            self.record_button.configure(state="disabled")
            ttk.Label(
                mic_row, text="(không có sounddevice/micro)", foreground="#666"
            ).pack(side="left", padx=8)

        result_frame = ttk.LabelFrame(self.stt_tab, text="Văn bản nhận dạng")
        result_frame.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        self.stt_text = tk.Text(result_frame, height=7, wrap="word")
        self.stt_text.pack(fill="both", expand=True, padx=8, pady=(8, 4))
        result_row = ttk.Frame(result_frame)
        result_row.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(result_row, text="Sao chép", width=12, command=self.copy_transcript).pack(
            side="left"
        )
        ttk.Button(result_row, text="Lưu .txt…", width=12, command=self.save_transcript).pack(
            side="left", padx=6
        )
        ttk.Button(result_row, text="Xóa", width=10, command=self.clear_transcript).pack(
            side="left"
        )

    def _build_log_frame(self) -> None:
        ttk.Label(self.root, text="Nhật ký", anchor="w").pack(fill="x", padx=10, pady=(8, 2))
        self.log_text = tk.Text(self.root, wrap="word", height=10)
        self.log_text.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    # --- helpers -----------------------------------------------------------

    def run(self) -> None:
        self.root.mainloop()

    def run_background(self, label: str, target) -> None:
        self.set_buttons("disabled")
        self.status_text.set(f"Status: {label}...")

        def worker() -> None:
            try:
                message = target()
            except ApiError as exc:
                message = f"LỖI: {exc}"
            except Exception as exc:
                message = f"LỖI: {exc}"
            if not self._closing:
                self.root.after(0, lambda: self.finish_action(message))

        threading.Thread(target=worker, daemon=True).start()

    def finish_action(self, message: str) -> None:
        self.set_buttons("normal")
        self.append_log(message)
        self.refresh_status()

    def set_buttons(self, state: str) -> None:
        buttons = [
            self.start_button,
            self.stop_button,
            self.status_button,
            self.docs_button,
            self.speak_button,
            self.stream_button,
            self.save_button,
            self.transcribe_button,
            self.stt_setup_button,
        ]
        if self.recorder.available:
            buttons.append(self.record_button)
        for button in buttons:
            button.configure(state=state)

    def current_text(self) -> str:
        text = self.text_input.get("1.0", "end").strip()
        if not text:
            raise ValueError("Chưa nhập văn bản.")
        return text

    def current_voice(self) -> str | None:
        return self.label_to_id.get(self.voice_var.get())

    def current_params(self) -> tuple[float, int]:
        return round(self.temperature_var.get(), 2), int(self.top_k_var.get())

    def on_slider_change(self, _value: str) -> None:
        temperature, top_k = self.current_params()
        self.temperature_label.configure(text=f"{temperature:.2f}")
        self.top_k_label.configure(text=str(top_k))
        if PARAM_PRESETS.get(self.preset_var.get()) != (temperature, top_k):
            self.preset_var.set("Tùy chỉnh")

    def apply_preset(self, _event=None) -> None:
        preset = PARAM_PRESETS.get(self.preset_var.get())
        if not preset:
            return
        temperature, top_k = preset
        self.temperature_var.set(temperature)
        self.top_k_var.set(top_k)
        self.temperature_label.configure(text=f"{temperature:.2f}")
        self.top_k_label.configure(text=str(top_k))

    # --- server control ----------------------------------------------------

    def powershell(self, script_name: str) -> str:
        """Run a project script and return its output.

        Output goes to a temp file rather than a pipe on purpose: the uvicorn process
        that start_server.ps1 spawns inherits the pipe handle and never closes it, so
        capture_output would block until the server itself exits.
        """
        with tempfile.TemporaryFile() as sink:
            process = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(SCRIPTS / script_name),
                ],
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                stdout=sink,
                stderr=subprocess.STDOUT,
                # keep the packaged .exe from flashing a console window
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            sink.seek(0)
            output = sink.read().decode("utf-8", errors="replace").strip()

        if process.returncode != 0:
            raise RuntimeError(
                output or f"{script_name} failed with exit code {process.returncode}"
            )
        return output or f"{script_name} completed."

    def start_server(self) -> None:
        # same path as app startup: start if needed, then wait until it answers
        self.ensure_server_running()

    def stop_server(self) -> None:
        self.run_background("đang tắt server", lambda: self.powershell("stop_server.ps1"))
        self.show_no_voices("server đã được tắt")
        self.show_no_languages("server đã được tắt", self.SERVER_DOWN_HINT)

    def refresh_all(self) -> None:
        self.refresh_status()
        self.reload_voices()
        self.reload_languages()
        self.update_logs()

    def refresh_status(self) -> None:
        def worker() -> None:
            try:
                data = self.client.health()
                message = (
                    f"Status: running | backend={data.get('backend')} "
                    f"| model={data.get('model_name')} | {data.get('sample_rate')} Hz "
                    f"| {data.get('voice_count')} giọng "
                    f"| streaming={'có' if data.get('supports_streaming') else 'không'}"
                )
            except Exception:
                message = "Status: stopped or not responding"
            if not self._closing:
                self.root.after(0, lambda: self.status_text.set(message))

        threading.Thread(target=worker, daemon=True).start()

    # --- voices ------------------------------------------------------------

    def reload_voices(self) -> None:
        def worker() -> None:
            try:
                data = self.client.voices()
            except Exception as exc:
                reason = str(exc)  # `exc` is gone by the time the callback runs
                self.ui_call(lambda: self.show_no_voices(reason))
                return
            self.ui_call(lambda: self.populate_voices(data))

        threading.Thread(target=worker, daemon=True).start()

    NO_VOICES_HINT = "(server chưa chạy — bấm Bật server)"

    def show_no_voices(self, reason: str) -> None:
        self.voices = []
        self.label_to_id = {}
        self.voice_box.configure(values=[self.NO_VOICES_HINT])
        self.voice_var.set(self.NO_VOICES_HINT)
        self.append_log(f"\nKhông tải được danh sách giọng: {reason}\n")

    def populate_voices(self, data: dict) -> None:
        self.voices = data.get("voices", [])
        self.label_to_id = {}
        labels = []
        for voice in self.voices:
            tag = "🦜 " if voice.get("source") == "custom" else ""
            if voice.get("id") == data.get("default_voice"):
                tag = f"★ {tag}"
            label = f"{tag}{voice.get('label')}"
            if label in self.label_to_id:
                label = f"{label} ({voice.get('id')})"
            self.label_to_id[label] = voice.get("id")
            labels.append(label)

        self.voice_box.configure(values=labels)
        default_id = data.get("default_voice")
        current = self.current_voice()
        target = current if current in self.label_to_id.values() else default_id
        for label, voice_id in self.label_to_id.items():
            if voice_id == target:
                self.voice_var.set(label)
                break
        else:
            if labels:
                self.voice_var.set(labels[0])
        self.append_log(f"\nĐã nạp {len(labels)} giọng đọc.\n")

    def set_default_voice(self) -> None:
        """Make the selected voice the one API calls get when they omit `voice`."""
        voice = self.current_voice()
        if not voice:
            messagebox.showwarning("Chưa có giọng", "Chưa chọn được giọng đọc nào.")
            return

        def request() -> str:
            result = self.client.set_default_voice(voice)
            self.root.after(0, self.reload_voices)
            return (
                f"Giọng mặc định của server (★) giờ là '{result.get('default_voice')}'. "
                "Mọi request POST /tts không kèm 'voice' sẽ dùng giọng này."
            )

        self.run_background(f"đặt '{voice}' làm giọng mặc định", request)

    def preview_voice(self) -> None:
        voice = self.current_voice()
        if not voice:
            messagebox.showwarning("Chưa có giọng", "Chưa chọn được giọng đọc nào.")
            return

        def request() -> str:
            audio = self.client.sample(voice)
            self.player.play_wav(audio)
            return f"Đang phát mẫu giọng '{voice}' ({len(audio)} bytes)."

        self.run_background(f"nghe thử giọng {voice}", request)

    # --- synthesis ---------------------------------------------------------

    def speak(self) -> None:
        try:
            text = self.current_text()
        except ValueError as exc:
            messagebox.showwarning("Thiếu văn bản", str(exc))
            return
        voice = self.current_voice()
        temperature, top_k = self.current_params()

        def request() -> str:
            audio = self.client.tts(text, voice, temperature, top_k)
            self.last_audio = audio
            self.player.play_wav(audio)
            return f"Đã sinh {len(audio)} bytes bằng giọng '{voice}'. Đang phát."

        self.run_background("đang sinh giọng nói", request)

    def speak_stream(self) -> None:
        try:
            text = self.current_text()
        except ValueError as exc:
            messagebox.showwarning("Thiếu văn bản", str(exc))
            return
        voice = self.current_voice()
        temperature, top_k = self.current_params()

        def request() -> str:
            sample_rate, chunks = self.client.stream(text, voice, temperature, top_k)
            collected = bytearray()

            def tee():
                for chunk in chunks:
                    collected.extend(chunk)
                    yield chunk

            played = self.player.play_pcm_stream(sample_rate, tee())
            from manager.player import pcm_to_wav

            self.last_audio = pcm_to_wav(bytes(collected), sample_rate)
            mode = "low-latency" if self.player.has_low_latency_output else "đệm sẵn (thiếu sounddevice)"
            return f"Streaming xong {played} bytes @ {sample_rate} Hz ({mode})."

        self.run_background("đang phát streaming", request)

    def save_wav(self) -> None:
        if not self.last_audio:
            messagebox.showinfo("Chưa có audio", "Hãy bấm Đọc trước khi lưu.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".wav",
            filetypes=[("WAV audio", "*.wav")],
            initialfile="tts.wav",
            initialdir=str(ROOT),
        )
        if not path:
            return
        Path(path).write_bytes(self.last_audio)
        self.append_log(f"\nĐã lưu {path}\n")

    # --- cloning -----------------------------------------------------------

    def pick_clone_file(self) -> None:
        path = filedialog.askopenfilename(
            filetypes=[("Audio", "*.wav *.mp3 *.flac *.ogg *.m4a"), ("Tất cả", "*.*")]
        )
        if path:
            self.clone_file_var.set(path)

    def clone_voice(self) -> None:
        name = self.clone_name_var.get().strip()
        path = self.clone_file_var.get()
        if not name:
            messagebox.showwarning("Thiếu tên", "Hãy đặt tên cho giọng mới.")
            return
        if not Path(path).is_file():
            messagebox.showwarning("Thiếu file", "Hãy chọn file âm thanh mẫu.")
            return

        def request() -> str:
            voice = self.client.clone(name, Path(path))
            self.root.after(0, self.reload_voices)
            return f"Đã thêm giọng '{voice.get('id')}'."

        self.run_background(f"đang thêm giọng {name}", request)

    # --- speech to text ----------------------------------------------------

    NO_LANGUAGE_HINT = "(chưa cài STT — bấm Cài đặt TinyASR)"
    SERVER_DOWN_HINT = NO_VOICES_HINT

    def reload_languages(self) -> None:
        def worker() -> None:
            try:
                data = self.client.stt_status()
            except Exception as exc:
                reason = str(exc)
                self.ui_call(
                    lambda: self.show_no_languages(reason, self.SERVER_DOWN_HINT)
                )
                return
            self.ui_call(lambda: self.populate_languages(data))

        threading.Thread(target=worker, daemon=True).start()

    def show_no_languages(self, reason: str, hint: str = NO_LANGUAGE_HINT) -> None:
        self.languages = []
        self.label_to_language = {}
        self.language_box.configure(values=[hint])
        self.language_var.set(hint)
        self.stt_status_text.set(f"STT: chưa sẵn sàng — {reason}")

    def populate_languages(self, data: dict) -> None:
        if not data.get("available"):
            self.show_no_languages(data.get("reason") or "không rõ lý do")
            return

        self.languages = data.get("languages", [])
        default_code = data.get("default_language")
        self.label_to_language = {}
        labels = []
        for item in self.languages:
            star = "★ " if item.get("code") == default_code else ""
            label = f"{star}{item.get('label')} ({item.get('code')})"
            self.label_to_language[label] = item.get("code")
            labels.append(label)

        self.language_box.configure(values=labels)
        current = self.current_language()
        target = current if current in self.label_to_language.values() else default_code
        for label, code in self.label_to_language.items():
            if code == target:
                self.language_var.set(label)
                break
        else:
            if labels:
                self.language_var.set(labels[0])

        self.stt_status_text.set(
            f"STT: sẵn sàng | engine={data.get('backend')} v{data.get('library_version')} "
            f"| {len(labels)} ngôn ngữ | mặc định={default_code} "
            f"| {data.get('threads')} luồng"
        )

    def current_language(self) -> str | None:
        return self.label_to_language.get(self.language_var.get())

    def set_default_language(self) -> None:
        """Make the selected language the one API calls get when they omit it."""
        language = self.current_language()
        if not language:
            messagebox.showwarning("Chưa có ngôn ngữ", "Chưa cài đặt gói ngôn ngữ nào.")
            return

        def request() -> str:
            result = self.client.set_default_language(language)
            self.root.after(0, self.reload_languages)
            return (
                f"Ngôn ngữ mặc định của STT (★) giờ là '{result.get('default_language')}'. "
                "Mọi request POST /stt không kèm 'language' sẽ dùng ngôn ngữ này."
            )

        self.run_background(f"đặt '{language}' làm ngôn ngữ mặc định", request)

    def install_stt(self) -> None:
        if not messagebox.askyesno(
            "Cài đặt TinyASR",
            "Tải mô hình tiếng Việt (~40 MB) và build thư viện nhận dạng.\n\n"
            "Cần internet, lần đầu mất vài phút. Tiếp tục?",
            default="yes",
        ):
            return

        def request() -> str:
            output = self.powershell("setup_tinyasr.ps1")
            self.root.after(0, self.reload_languages)
            return output[-4000:]

        self.run_background("đang cài đặt TinyASR", request)

    def pick_stt_file(self) -> None:
        path = filedialog.askopenfilename(
            filetypes=[
                ("Audio", "*.wav *.mp3 *.flac *.ogg *.opus"),
                ("Tất cả", "*.*"),
            ]
        )
        if path:
            self.stt_file_var.set(path)

    def transcribe_file(self) -> None:
        path = self.stt_file_var.get()
        if not Path(path).is_file():
            messagebox.showwarning("Thiếu file", "Hãy chọn file âm thanh cần nhận dạng.")
            return
        self.transcribe_path(Path(path))

    def transcribe_path(self, path: Path, remove_after: bool = False) -> None:
        language = self.current_language()

        def request() -> str:
            try:
                result = self.client.transcribe(path, language)
            finally:
                if remove_after:
                    path.unlink(missing_ok=True)
            self.root.after(0, lambda: self.show_transcript(result))
            return (
                f"Nhận dạng xong {result.get('duration')} giây audio "
                f"trong {result.get('elapsed')} giây "
                f"(ngôn ngữ {result.get('language')})."
            )

        self.run_background("đang nhận dạng giọng nói", request)

    def toggle_recording(self) -> None:
        if self.recorder.is_recording:
            path = self.recorder.stop()
            self.record_button.configure(text="● Ghi âm từ micro")
            if path is None:
                self.append_log("\nKhông ghi được dữ liệu từ micro.\n")
                return
            self.stt_file_var.set("(bản ghi từ micro)")
            self.transcribe_path(path, remove_after=True)
            return

        try:
            self.recorder.start()
        except RecorderUnavailable as exc:
            messagebox.showerror("Không ghi âm được", str(exc))
            return
        self.record_button.configure(text="■ Dừng và nhận dạng")
        self.append_log("\nĐang ghi âm... bấm 'Dừng và nhận dạng' khi nói xong.\n")

    def show_transcript(self, result: dict) -> None:
        self.stt_text.delete("1.0", "end")
        self.stt_text.insert("end", result.get("text", ""))
        self.stt_text.see("end")

    def copy_transcript(self) -> None:
        text = self.stt_text.get("1.0", "end").strip()
        if not text:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.append_log("\nĐã sao chép văn bản vào clipboard.\n")

    def save_transcript(self) -> None:
        text = self.stt_text.get("1.0", "end").strip()
        if not text:
            messagebox.showinfo("Chưa có văn bản", "Hãy nhận dạng một file trước khi lưu.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Văn bản", "*.txt")],
            initialfile="transcript.txt",
            initialdir=str(ROOT),
        )
        if not path:
            return
        Path(path).write_text(text, encoding="utf-8")
        self.append_log(f"\nĐã lưu {path}\n")

    def clear_transcript(self) -> None:
        self.stt_text.delete("1.0", "end")

    # --- logs --------------------------------------------------------------

    def tick_logs(self) -> None:
        """The only place that re-arms the timer, so there is never more than one."""
        if self._closing:
            return
        if self.root.state() != "iconic":  # nobody is looking while minimized
            self.update_logs()
        self.root.after(LOG_INTERVAL_MS, self.tick_logs)

    def update_logs(self) -> None:
        parts = []
        for path in (OUT_LOG, ERR_LOG):
            lines = read_tail(path, 60)
            if lines:
                parts.append("\n".join([f"--- {path.name} ---", *lines]))
        if self.messages:
            parts.append("--- Ứng dụng ---\n" + "\n".join(self.messages))

        content = "\n".join(parts)
        if content == self._shown_log:
            return
        self._shown_log = content
        first, last = self.log_text.yview()
        self.log_text.delete("1.0", "end")
        self.log_text.insert("end", content)
        if last >= 1.0:
            self.log_text.see("end")
        else:  # the user scrolled up to read something: stay there
            self.log_text.yview_moveto(first)

    def append_log(self, text: str) -> None:
        self.messages.append(f"[{time.strftime('%H:%M:%S')}] {text.strip()}")
        self.update_logs()
        self.log_text.see("end")


def main() -> None:
    if not single_instance.acquire("TTS-Manager"):
        single_instance.show_window(WINDOW_TITLE)
        return
    try:
        TtsManagerUi(minimized="--minimized" in sys.argv[1:]).run()
    except Exception as exc:
        messagebox.showerror("TTS Manager Error", str(exc))
