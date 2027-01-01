# Vietnamese Offline TTS + STT Server

FastAPI server giọng nói tiếng Việt offline, hai chiều:

- **Đọc văn bản (TTS)** — **VieNeu-TTS v3 Turbo** (48 kHz, 20 giọng preset, clone giọng, streaming,
  thẻ cảm xúc), có Piper `vi_VN-vais1000-medium` làm fallback.
- **Nhận dạng giọng nói (STT)** — **TinyASR** của Telegram (Apache-2.0), gói tiếng Việt 40 MB chạy
  thẳng trên CPU, mặc định là tiếng Việt.

Server vẫn nghe ở cổng **8000** và `POST /tts` với body `{"text": "..."}` vẫn hoạt động y như
phiên bản cũ — mọi tham số mới và mọi endpoint STT đều là phần thêm, không đụng vào đường cũ.

## Yêu cầu

- Python 3.10-3.12 để chạy local, hoặc Docker Desktop
- Internet cho lần setup đầu (tải dependency, model VieNeu ~500 MB, Piper fallback, model STT 40 MB)
- Riêng STT: cần **Rust + git** trên *một* máy để build `native\tinyasr.dll` một lần; các máy khác
  chỉ cần copy file DLL đó theo dự án.

Sau khi model đã nằm trong cache, server chạy hoàn toàn offline.

## Chạy local trên Windows

```powershell
.\scripts\setup_windows.ps1   # setup lần đầu (tự tạo lại .venv nếu venv cũ hỏng)
.\scripts\setup_tinyasr.ps1   # cài STT: model tiếng Việt + build tinyasr.dll
.\scripts\run_local.ps1       # chạy server nền
.\open_manager.bat            # mở app quản lý có chọn giọng
```

`setup_tinyasr.ps1 -Languages vi,en,zh` để tải thêm ngôn ngữ khác (danh sách 37 gói / 75 ngôn ngữ ở
[huggingface.co/TelegramMessenger/TinyASR](https://huggingface.co/TelegramMessenger/TinyASR)). Không
chạy script này thì TTS vẫn chạy bình thường, chỉ các endpoint `/stt` trả 503 kèm lý do.

Quản lý server:

```powershell
.\scripts\start_server.ps1   # bật server nền
.\scripts\status_server.ps1  # kiểm tra server có chạy không
.\scripts\watch_logs.ps1     # xem log realtime
.\scripts\stop_server.ps1    # tắt server
```

## App quản lý (`TTS-Manager.exe`)

Chạy bằng một trong hai cách:

- **`TTS-Manager.exe`** — bấm đúp, không cần Python trên máy chạy nó, không hiện cửa sổ đen.
  Giữ file này **ở thư mục gốc dự án**: nó tìm `scripts\` và `logs\` ngay cạnh nó.
- `open_manager.bat` — chạy thẳng từ mã nguồn bằng `.venv`.

Build lại exe sau khi sửa mã nguồn:

```powershell
.\scripts\build_manager_exe.ps1
```


- Bật/tắt server, xem trạng thái và log như trước.
- **Chọn giọng đọc** từ danh sách server trả về, có nút ▶ nghe thử từng giọng. Dropdown này chỉ áp
  dụng cho nút Đọc của app; muốn ứng dụng khác gọi API cũng nhận giọng đó thì bấm **Đặt làm mặc
  định cho API** (giọng mặc định có dấu ★).
- Nhập văn bản rồi bấm **Đọc** (sinh xong mới phát) hoặc **Đọc streaming** (phát ngay từng đoạn),
  **Lưu WAV…** để xuất file.
- **Tham số**: preset *Ổn định / Tự nhiên / Biểu cảm* hoặc chỉnh tay `temperature`, `top_k`.
- **Clone giọng**: chọn file mẫu 3-8 giây, đặt tên, giọng mới xuất hiện ngay trong danh sách và
  được nạp lại ở những lần khởi động sau.

App có hai tab:

**Tab `Nhận dạng giọng nói (STT)`**

- Dòng trạng thái cho biết engine, phiên bản thư viện, số ngôn ngữ đã cài, ngôn ngữ mặc định và số
  luồng. Chưa cài thì ghi rõ thiếu gì kèm nút **Cài đặt TinyASR** (chạy `setup_tinyasr.ps1`, xong là
  dùng được ngay, không cần khởi động lại server).
- **Ngôn ngữ**: chọn trong danh sách gói đã cài (mặc định ★ là tiếng Việt). Nút **Đặt làm mặc định
  cho API** đổi ngôn ngữ mà `POST /stt` dùng khi request không gửi `language`.
- **Nguồn âm thanh**: chọn file (`.wav .mp3 .flac .ogg .opus`) rồi bấm **Chuyển thành văn bản**,
  hoặc bấm **● Ghi âm từ micro** → nói → **■ Dừng và nhận dạng** (ghi 16 kHz mono, nhận dạng xong thì
  file tạm bị xóa).
- Kết quả hiện trong ô văn bản, có nút **Sao chép**, **Lưu .txt…**, **Xóa**.

- **Khởi động cùng Windows** (ô đánh dấu góc phải, mặc định tắt): bật lên thì mỗi lần đăng nhập
  Windows, app tự mở ở dạng thu nhỏ và tự bật server. Chỉ ghi một mục `TTS-Manager` trong
  `HKCU\...\Run`, không cần quyền admin. Nếu dời thư mục dự án thì đánh dấu lại. Lưu ý: chạy khi
  **đăng nhập**, không phải ngay khi máy bật mà chưa ai đăng nhập.
- Chỉ có một cửa sổ app: mở lần hai sẽ đưa cửa sổ đang chạy lên trước.
- **Mở app là tự bật server.** Lúc khởi động, nếu server chưa chạy thì app tự gọi
  `start_server.ps1` rồi chờ tới khi `/health` phản hồi mới nạp danh sách giọng (mất ~15-90 giây
  cho lần nạp model). Server chưa lên thì dropdown ghi rõ `(server chưa chạy — bấm Bật server)`
  chứ không để trống khó hiểu.
- **Đóng cửa sổ là tắt luôn server.** Khi bấm X, app hỏi "Tắt luôn server TTS?" — chọn Yes thì
  server dừng hẳn (không còn tiến trình python nào chạy nền, file PID được dọn); chọn No nếu bạn
  muốn giữ server chạy cho ứng dụng khác gọi API.

Phát streaming mượt nhất khi có `sounddevice` (đã nằm trong `requirements.txt`); nếu thiếu, app tự
đệm hết rồi phát bằng `winsound`.

## Chuyển sang máy khác

**Đừng copy thư mục `.venv`.** Nó ghi cứng đường dẫn Python của máy cũ nên sang máy mới sẽ báo
`No Python at '...'` và server không bật được. Cũng bỏ luôn `build\` và `tools\` cho nhẹ.

Nên copy: `app\`, `manager\`, `scripts\`, `models\` (gồm cả `models\tinyasr\`), `native\`, `piper\`,
`voices\`, `hf-cache\`, `requirements*.txt`, `manager_ui.py`, `TTS-Manager.exe`, `open_manager.bat`,
`README.md`. Copy `native\tinyasr.dll` là máy mới có STT ngay, **không cần cài Rust**; thư mục
`native\tinyasr-src\` chỉ để build lại nên bỏ qua được.

Trên máy mới, chạy một lần:

```powershell
.\scripts\setup_windows.ps1
```

Script tự tải `uv` về `tools\` rồi dùng nó cài Python 3.11 + thư viện, nên **máy đích không cần cài
sẵn Python**. Nếu tải `uv` không được (chặn mạng) thì nó quay sang dùng Python 3.10-3.12 có sẵn trên
máy; không có cái nào thì báo lỗi rõ ràng.

Copy kèm `hf-cache\` (~765 MB) thì máy mới **không phải tải lại model** VieNeu — server đọc cache
ngay trong thư mục dự án (`HF_HOME` được `start_server.ps1` trỏ vào đó).

## Chạy bằng Docker

```powershell
docker compose build
docker compose up
```

Model VieNeu và giọng clone được giữ trong volume `hf-cache` và `voices`.

Image Docker chỉ có TTS: `native\tinyasr.dll` là thư viện Windows nên trong container các endpoint
`/stt` trả 503 kèm lý do. Muốn STT trong Docker thì phải build `libtinyasr.so` cho Linux
(`cargo build --release --features c-api` trong `native/tinyasr-src`, thêm `cdylib` vào `crate-type`)
rồi mount vào `TINYASR_LIBRARY`.

## API

Server: `http://localhost:8000` — tài liệu tương tác tại `/docs`.

### `GET /health`

```json
{
  "status": "ok",
  "model_loaded": true,
  "backend": "vieneu",
  "model_name": "VieNeu-TTS-v3turbo-fp32",
  "sample_rate": 48000,
  "default_voice": "Adam",
  "voice_count": 20,
  "supports_streaming": true,
  "supports_cloning": true
}
```

### `GET /voices`

```json
{
  "default_voice": "Adam",
  "voices": [
    { "id": "Adam", "label": "Adam — Nam · Nam · Giọng đọc tự nhiên", "source": "preset" },
    { "id": "Trúc Ly", "label": "Trúc Ly — Nữ · Bắc · Phong cách tự nhiên", "source": "preset" }
  ]
}
```

`source` là `preset`, `custom` (giọng đã clone) hoặc `piper` (đang chạy fallback).

### `PUT /voices/default`

```json
{ "voice": "Mỹ Duyên" }
```

Đặt giọng mặc định cho **cả server**: từ lúc này mọi request `POST /tts` không kèm `voice` đều đọc
bằng giọng đó. Lưu vào `voices/settings.json` nên còn nguyên sau khi khởi động lại. Trong app quản
lý, nút **Đặt làm mặc định cho API** làm đúng việc này; giọng mặc định hiện tại được đánh dấu ★
trong danh sách.

Thứ tự ưu tiên: `voice` trong request → giọng đặt bằng `PUT /voices/default` → `VIENEU_DEFAULT_VOICE`
→ giọng mặc định của model (`Adam`).

### `GET /voices/{voice_id}/sample`

Trả WAV đọc thử một câu ngắn bằng giọng đó. Lần đầu sinh mới, các lần sau lấy từ cache đĩa.

### `POST /tts`

```json
{
  "text": "Xin chào Việt Nam",
  "voice": "Trúc Ly",
  "temperature": 0.8,
  "top_k": 25
}
```

Chỉ `text` là bắt buộc. Thiếu `voice` thì dùng giọng mặc định. Response: `audio/wav`.

Văn bản dùng được thẻ cảm xúc: `[cười]`, `[thở dài]`, `[hắng giọng]`.

```powershell
Invoke-RestMethod `
  -Method Post `
  -Uri http://localhost:8000/tts `
  -ContentType "application/json" `
  -Body '{"text":"Xin chào Việt Nam","voice":"Trúc Ly"}' `
  -OutFile tts.wav
```

### `POST /tts/stream?format=wav|pcm`

Cùng body với `/tts`, trả audio theo từng đoạn ngay khi sinh xong (nghe được sau ~vài trăm ms thay
vì chờ cả câu). `format=wav` (mặc định) có header WAV; `format=pcm` là PCM `s16le` mono thô. Tần số
lấy mẫu nằm trong header `X-Sample-Rate`.

### `POST /voices/clone`

`multipart/form-data` với `name` (tên giọng) và `file` (mẫu 3-8 giây, `.wav .mp3 .flac .ogg .m4a`).
Giọng mới dùng được ngay qua `voice: "<name>"` và được nạp lại sau khi khởi động lại server.

### `GET /stt/status`

Tình trạng engine nhận dạng, gọi được cả khi chưa cài:

```json
{
  "available": true,
  "reason": null,
  "backend": "tinyasr",
  "default_language": "vi",
  "languages": [{"code": "vi", "label": "Tiếng Việt", "model": "vi.tzf"}],
  "library": "native\\tinyasr.dll",
  "library_version": 10,
  "models_dir": "models\\tinyasr",
  "threads": 4,
  "packs": ["vi.tzf"],
  "loaded_packs": ["vi.tzf"]
}
```

Chưa cài thì `available: false` và `reason` nói rõ thiếu DLL, thiếu `silero_vad.onnx` hay thiếu gói
ngôn ngữ.

### `GET /stt/languages` · `PUT /stt/language`

Danh sách ngôn ngữ đã cài kèm ngôn ngữ mặc định; `PUT` với body `{"language": "vi"}` đổi mặc định
cho toàn server (ghi vào `models/tinyasr/settings.json`, giữ qua các lần khởi động lại).

### `POST /stt`

`multipart/form-data`:

| Trường | Bắt buộc | Ý nghĩa |
|---|---|---|
| `file` | có | `.wav .mp3 .flac .ogg .opus .aiff .au` — tự đổi về mono 16 kHz |
| `language` | không | mã ngôn ngữ; bỏ trống thì dùng mặc định (`vi`) |
| `segments` | không | `true` để trả kèm mốc thời gian từng từ |

```bash
curl -X POST http://localhost:8000/stt -F "file=@ghiam.wav"
```

```json
{"text": "bệnh viện thông báo lịch khám bệnh trong tuần tới", "language": "vi",
 "duration": 8.32, "elapsed": 0.232}
```

Model 40 MB chỉ nạp ở request `/stt` đầu tiên, nên khởi động server không chậm thêm.

### Mã lỗi

| Mã | Khi nào |
|----|---------|
| 400 | text rỗng, tên giọng rỗng, file mẫu sai định dạng, file âm thanh rỗng hoặc không giải mã được |
| 404 | `voice` không tồn tại (kèm `available_voices`), `language` chưa cài (kèm `available_languages`) |
| 422 | `temperature` / `top_k` ngoài khoảng cho phép |
| 501 | đang chạy Piper fallback mà gọi streaming hoặc clone |
| 503 | chưa cài TinyASR (thiếu DLL hoặc gói ngôn ngữ) — `detail` nói rõ thiếu gì |

## Cấu hình

| Biến | Mặc định | Ý nghĩa |
|------|----------|---------|
| `TTS_ENGINE` | `vieneu` | `vieneu` hoặc `piper` |
| `VIENEU_MODE` | `v3turbo` | chế độ model của VieNeu |
| `VIENEU_BACKEND` | `auto` | `auto` / `onnx` (CPU) / `pytorch` (GPU) |
| `VIENEU_PRECISION` | `fp32` | `int8` nhanh hơn ~1.6x nhưng cần CPU có VNNI |
| `VIENEU_THREADS` | (engine tự chọn) | số luồng intra-op cho ONNX trên CPU |
| `VIENEU_DEFAULT_VOICE` | giọng mặc định của model | ép giọng mặc định |
| `VIENEU_TEMPERATURE` | (mặc định của VieNeu: 0.8) | ghi đè temperature |
| `VIENEU_TOP_K` | (mặc định của VieNeu: 25) | ghi đè top_k |
| `VOICES_DIR` | `voices` | nơi lưu giọng clone và cache file nghe thử |
| `TTS_FALLBACK_TO_PIPER` | `true` | tự chuyển sang Piper nếu VieNeu không nạp được |
| `HF_HUB_OFFLINE` | (tự động) | trống = đủ model trong cache thì không hỏi Hugging Face; `0` = luôn hỏi (để lấy bản model mới); `1` = không bao giờ |
| `HF_TOKEN` | (không có) | token Hugging Face, chỉ ảnh hưởng hạn mức tải |
| `PIPER_EXE` / `PIPER_MODEL` / `PIPER_MODEL_NAME` | như cũ | cấu hình Piper fallback |
| `STT_LANGUAGE` | `vi` | ngôn ngữ nhận dạng mặc định (UI ghi đè bằng `settings.json`) |
| `TINYASR_MODELS_DIR` | `models/tinyasr` | nơi để `*.tzf` và `silero_vad.onnx` |
| `TINYASR_LIBRARY` | `native/tinyasr.dll` | đường dẫn thư viện TinyASR |
| `TINYASR_THREADS` | `min(4, số nhân)` | số luồng cho một lần nhận dạng |
| `TINYASR_BEAM` | `0` (mặc định của thư viện: 4) | `1` = greedy, nhanh nhất; lớn hơn = chính xác hơn |

## Hiệu năng đo thực tế

Đo trên CPU Intel i3-12100 (4 nhân), backend ONNX, không GPU. RTF = thời gian sinh / độ dài audio,
càng nhỏ càng nhanh; RTF < 1 là nhanh hơn thời gian thực.

| Trường hợp | fp32 (mặc định) | int8 |
|---|---|---|
| `POST /tts`, câu ~3.7 giây | 2.0 s (RTF 0.54) | 1.5 s (RTF 0.43) |
| `POST /tts/stream`, câu ~3.4 giây | tiếng đầu 2.5-2.8 s, RTF 1.2-1.34 | tiếng đầu ~2.2 s, RTF ~1.02 |
| `POST /tts`, đoạn 340 ký tự (~17 giây audio) | 12.7 s (RTF 0.74) | - |
| `POST /tts/stream`, cùng đoạn đó | tiếng đầu 2.5 s, tổng 12.5 s | - |

Rút ra:

- **Văn bản ngắn thì dùng `/tts`** — sinh cả câu còn nhanh hơn chờ đoạn đầu của streaming.
- **Văn bản dài thì dùng `/tts/stream`** — tổng thời gian như nhau nhưng nghe được sau ~2.5 giây
  thay vì chờ hết 12.7 giây.
- `VIENEU_PRECISION=int8` nhanh hơn ~25%. Chỉ nên bật trên CPU có VNNI (Intel gen 10 trở lên,
  AMD Zen 4 trở lên); CPU cũ hơn có thể bị méo tiếng. Nghe thử trước khi dùng cho sản phẩm.
- Lần chạy đầu tiên mất ~90 giây (tải model + khởi tạo). Những lần sau server nạp thẳng từ cache,
  không hỏi Hugging Face: ~13 giây tính từ lúc mở app tới khi API sẵn sàng, không cần mạng.
- Server nghe cả `0.0.0.0` và `::1`. Nếu chỉ nghe IPv4 thì trên Windows mỗi lần gọi
  `http://localhost:8000` mất thêm 2 giây do hệ điều hành thử IPv6 trước.

### Nhận dạng giọng nói (TinyASR, cùng máy, 4 luồng)

| Trường hợp | Thời gian | RTF |
|---|---|---|
| `POST /stt`, audio 3.76 giây, request đầu (nạp gói 40 MB) | 1.49 s | 0.40 |
| `POST /stt`, audio 8.32 giây, gói đã nạp | 0.39 s → 0.23 s | 0.046 → 0.028 |

Tức là nhanh hơn thời gian thực khoảng 20-35 lần. Thời gian trong trường `elapsed` của response là
thời gian nhận dạng. Trong lúc nhận dạng, các request khác vẫn được trả lời ngay (đo với file 166
giây: `/health` chậm nhất 0.03 giây).

### Về dòng cảnh báo `unauthenticated requests to the HF Hub`

Không phải lỗi, và chỉ còn xuất hiện ở lần tải model đầu tiên (hoặc khi đặt `HF_HUB_OFFLINE=0`):
Hugging Face nhắc rằng request không kèm token có hạn mức tải thấp hơn. Muốn hết hẳn thì đặt
`HF_TOKEN=<token>` (miễn phí ở huggingface.co/settings/tokens).

## Kiểm thử

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest tests -q
```

64 test, dùng backend giả nên chạy được mà không cần tải model TTS lẫn STT.
