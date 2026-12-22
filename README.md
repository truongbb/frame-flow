# FrameFlow

Ứng dụng desktop **cá nhân, chạy trên máy của bạn** để Việt hoá video ngắn: tải video từ Bilibili, Douyin, RedNote (Xiaohongshu) hoặc dùng file có sẵn → đọc phụ đề gốc (OCR) hoặc nghe lời thoại (ASR) → dịch sang tiếng Việt → tạo giọng đọc tiếng Việt → chỉnh sửa → render MP4 bằng FFmpeg ngay trên máy.

- Nền tảng: **macOS (Apple Silicon)** và **Windows 11 x64**.
- Không cần VPS. Engine, cơ sở dữ liệu, video, model và khoá API đều nằm trên máy của bạn; với bộ local mặc định thì không cần tài khoản online nào (chỉ cần cookie khi tải video yêu cầu đăng nhập).
- Mặc định dùng **bộ miễn phí chạy local**: dịch bằng **Ollama** (`qwen3:8b`), lồng tiếng bằng **F5-TTS** (model `f5-tts-vi-vivoice`, đọc theo một đoạn giọng mẫu). Với cấu hình này, nội dung không rời khỏi máy (ngoài việc tải video từ nền tảng).
- Có thể chuyển sang dịch vụ trả phí: **Anthropic Claude** (dịch) và **Azure TTS** (giọng đọc). Khi bật các dịch vụ này, câu phụ đề cần dịch/đọc sẽ được gửi tới máy chủ của nhà cung cấp.

> Trạng thái: Phase 1, bản build cá nhân **chưa ký số** (unsigned). Bộ test tự động chạy xanh, nhưng các mục nghiệm thu thủ công trong [`docs/phase-1-acceptance-report.md`](docs/phase-1-acceptance-report.md) vẫn đang ở trạng thái *unverified*.

---

## Mục lục

- [Tính năng](#tính-năng)
- [Quy trình sử dụng](#quy-trình-sử-dụng)
- [Cài đặt bản build](#cài-đặt-bản-build)
- [Các phiên bản phát hành](#các-phiên-bản-phát-hành)
- [Kiến trúc](#kiến-trúc)
- [Cấu trúc thư mục](#cấu-trúc-thư-mục)
- [Phát triển](#phát-triển)
- [Kiểm tra và test](#kiểm-tra-và-test)
- [Đóng gói bản cài](#đóng-gói-bản-cài)
- [CLI `frameflow`](#cli-frameflow)
- [Dữ liệu, sao lưu và bảo mật](#dữ-liệu-sao-lưu-và-bảo-mật)
- [Tài liệu](#tài-liệu)
- [Lưu ý sử dụng](#lưu-ý-sử-dụng)

---

## Tính năng

**Nhập video**
- Dán nhiều link cùng lúc (Bilibili, Douyin, RedNote) hoặc thêm file video local, rồi bấm **Download all**.
- Tải bằng `yt-dlp` (cập nhật và quay lui phiên bản ngay trong Settings), tự tạo bản proxy để xem trước nhanh.
- Lưu cookie/đăng nhập của từng nền tảng một cách mã hoá khi cần tải nội dung yêu cầu đăng nhập.

**Thiết lập từng video (Video setup)** — màn hình chính sau khi tải xong
- Tua đến khung hình có phụ đề rồi **vẽ ô phụ đề** ngay trên video. Một ô này làm ba việc:
  1. là vùng để OCR đọc phụ đề tiếng Trung;
  2. tự tạo một mask **làm mờ** (hoặc tô màu đặc) che phụ đề gốc;
  3. là khung đặt phụ đề tiếng Việt khi render (preview và bản render dùng chung một cách đặt chữ).
- Vẽ thêm **ô logo** (làm mờ/tô màu) và **watermark** chữ.
- Chỉnh cỡ chữ, màu chữ, viền, nền phụ đề; âm lượng tiếng gốc và giọng Việt; tách giọng gốc khỏi nhạc nền (HDemucs) để bỏ hẳn hoặc giảm nhỏ giọng gốc mà vẫn giữ nhạc; lật hình; tỉ lệ khung đầu ra.
- Chọn giọng đọc. Với F5-TTS (mặc định) **bắt buộc có giọng mẫu**: tải lên một đoạn **3–15 giây** kèm đúng câu thoại trong đoạn đó (hoặc dùng giọng mẫu đã gắn sẵn trong preset khi nhập batch). Giọng mẫu chỉ áp dụng cho video đó. Với Azure TTS thì chọn giọng có sẵn.
- **Áp dụng preset** hoặc **lưu thành preset** (preset lưu cả các ô, nên các video cùng kênh/bố cục chỉ cần kiểm tra lại).
- **Start**: chạy tiếp extract → dịch → lồng tiếng → render preview cho video đó. Trang batch có nút **Start all ready** để chạy mọi video đã sẵn sàng.

**Trạng thái mỗi video**: `Downloading` → `Needs setup` → `Ready to start` → `Processing` → `Review` → `Done` (hoặc `Failed`).

**Trích xuất phụ đề**
- OCR phụ đề in cứng (RapidOCR, model `rapidocr-ppocrv4-zh`).
- ASR lời thoại (faster-whisper, model `faster-whisper-large-v3-turbo`), có thể chạy trên giọng đã tách khỏi nhạc nền.
- Chế độ hybrid (OCR + ASR) và lấy phụ đề nhúng sẵn trong file.

**Dịch và lồng tiếng**
- Dịch theo từng câu, giữ nguyên mốc thời gian và câu gốc; có glossary (bảng thuật ngữ) theo preset.
- Ước lượng độ dài câu dịch theo tốc độ đọc; tự rút gọn hoặc mượn khoảng lặng để giọng đọc vừa khung thời gian.
- Với dịch vụ trả phí: có giới hạn chi tiêu theo ngày và cơ chế xác nhận khi không rõ một request đã bị tính tiền hay chưa, tránh gửi trùng.

**Trình chỉnh sửa (Editor)**
- Sửa nội dung, thời gian từng câu phụ đề; undo/redo.
- Chỉnh style phụ đề, mask, watermark (chữ hoặc ảnh), crop, lật hình, trộn âm thanh.
- Xem trước phụ đề ASS trực tiếp bằng JASSUB (gần đúng: kiểu chữ có thể khác đôi chút); bấm *Render preview* để có bản xem trước render thật bằng FFmpeg.

**Render**
- Render MP4 local bằng FFmpeg (được đóng gói sẵn cùng app và kiểm tra tính toàn vẹn).
- Job có thể tiếp tục sau khi bị gián đoạn; các bước đã xong (nhất là bước tốn tiền) không bị chạy lại.

**Khác**: trang Diagnostics (runtime, FFmpeg, yt-dlp, thư mục model), cài đặt (hoặc cài lại) model trong Settings, chọn thư mục chứa model.

---

## Quy trình sử dụng

1. **Tạo project**: chọn một thư mục trên máy để chứa video và kết quả của project.
2. **Nhập video**: *New batch* → dán link hoặc thêm file → (tuỳ chọn) chọn preset trong ô *Pre-fill setup* → **Download all**.
3. **Thiết lập từng video**: trong thư viện hoặc trang batch, bấm **Set up video** → vẽ ô phụ đề lên dòng chữ Trung, vẽ ô logo nếu có → chỉnh chữ, âm thanh, giọng → **Save setup** → **Start**.
   - Video được tạo bằng preset đã có vùng phụ đề sẽ ở trạng thái *Ready to start*; khi đó chỉ cần bấm **Start all ready** ở trang batch.
4. **Review**: mở **Open in editor** để sửa câu dịch, thời gian, giọng đọc; bấm *Render preview* để xem lại bản nháp.
5. **Render**: ở trang batch bấm **Render all ready** để render bản cuối cho các video đã sẵn sàng, rồi bấm *Open output folder* trên thẻ video trong thư viện để lấy file MP4.

Nên cài model trước khi chạy lần đầu: **Settings → Models**. Nếu dùng bộ miễn phí, hãy cài [Ollama](https://ollama.com) trên cùng máy và tải model `qwen3:8b` (`ollama pull qwen3:8b`). FrameFlow chỉ kết nối tới Ollama qua địa chỉ loopback (máy cục bộ).

---

## Cài đặt bản build

**macOS**: mở file `FrameFlow_<phiên bản>_aarch64.dmg`, kéo FrameFlow vào *Applications*. Vì bản build chưa ký số, lần đầu mở hãy **chuột phải → Open** (hoặc *System Settings → Privacy & Security → Open Anyway*) khi Gatekeeper hỏi.

**Windows**: tải gói portable ZIP từ trang Releases, giải nén vào thư mục riêng rồi chạy `frameflow-desktop.exe`. Khi SmartScreen cảnh báo, chọn *More info → Run anyway*.

## Các phiên bản phát hành

Trang [GitHub Releases](https://github.com/truongbb/frame-flow/releases) là nơi theo dõi các version chính thức. Mỗi release chứa changelog tự sinh từ các commit và artifact theo hệ điều hành:

- Windows 11 x64: gói portable ZIP.
- macOS Apple Silicon: file DMG.
- `SHA256SUMS.txt`: checksum để kiểm tra file tải về.

Release mới được tạo khi đẩy tag theo dạng `vMAJOR.MINOR.PATCH`, ví dụ:

```sh
git tag v0.1.0
git push origin v0.1.0
```

Sau mỗi lần cài đặt hoặc khởi động lại engine, nên mở **Diagnostics** để kiểm tra runtime, FFmpeg, yt-dlp và thư mục model. Chi tiết vận hành xem [`docs/phase-1-operations.md`](docs/phase-1-operations.md).

---

## Kiến trúc

```
┌──────────────────────────────────────────────┐
│  Tauri 2 (Rust) — cửa sổ, hộp thoại file,    │
│  vòng đời app, khởi động/giám sát sidecar     │
│  ┌────────────────────────────────────────┐  │
│  │ React 19 + TypeScript + Vite (UI)      │  │
│  │ zustand, JASSUB (xem trước phụ đề ASS) │  │
│  └───────────────┬────────────────────────┘  │
└──────────────────┼───────────────────────────┘
        HTTP + WebSocket qua 127.0.0.1 (cổng ngẫu nhiên, có token)
┌──────────────────┴───────────────────────────┐
│  Engine Python 3.12 (FastAPI sidecar)        │
│  SQLite · hàng đợi job · yt-dlp · FFmpeg     │
│  OCR / ASR / tách nhạc · dịch · TTS · render │
└──────────────────────────────────────────────┘
```

- **Shell**: Tauri 2 + Rust quản lý cửa sổ và tiến trình engine. Engine chỉ lắng nghe trên loopback với cổng ngẫu nhiên và token xác thực.
- **UI**: React + TypeScript + Vite. Kiểu dữ liệu API được sinh tự động từ OpenAPI của engine (`apps/desktop/src/lib/api/schema.d.ts`) — không sửa tay.
- **Engine**: Python 3.12, FastAPI, Pydantic, SQLite (migration tự chạy khi khởi động), hàng đợi job có thể tiếp tục sau khi bị gián đoạn, theo dõi tiến độ qua WebSocket.
- **Đóng gói**: runtime Python được dựng sẵn (cơ chế `pbs-uv`, các extra `ocr`, `asr`, `separation`, `tts-local`) cùng FFmpeg và yt-dlp đã ghim phiên bản (`packaging/pins`).

---

## Cấu trúc thư mục

```
apps/desktop/            Ứng dụng desktop
  src/                   UI React (features/: sources, editor, jobs, presets, settings, diagnostics, projects)
  src-tauri/             Shell Tauri/Rust và quản lý sidecar
engine/frameflow/        Engine Python
  api/                   Route FastAPI và schema
  domain/                Model nghiệp vụ (preset, render spec, job, nguồn video…)
  db/                    SQLite, migration, repository
  jobs/                  Hàng đợi, chuỗi job, worker, dọn dẹp
  media/                 sources (tải video), extraction (OCR/ASR), separation, localization,
                         render (FFmpeg/ASS), tts_local (F5), models (catalog/cài đặt)
  providers/             Adapter dịch/TTS: ollama, anthropic, f5, azure
  services/              Nghiệp vụ cấp cao (intake, preset, setup, start, render…)
packaging/               Dựng runtime, ghim phiên bản công cụ, kiểm tra bản build
tests/                   engine/ (pytest), ui/ (vitest), packaging/
docs/                    Thiết kế, kế hoạch, kết quả khả thi, vận hành, checklist phát hành
```

---

## Phát triển

### Yêu cầu

| Công cụ | Phiên bản |
| --- | --- |
| Python | 3.12 (quản lý bằng [`uv`](https://docs.astral.sh/uv/)) |
| Node.js | 24.x |
| pnpm | 11.25.0 (khai báo trong `packageManager`; có thể dùng qua `corepack`) |
| Rust | 1.99.0 (theo `rust-toolchain.toml`) |
| FFmpeg | cần có trên máy khi chạy test media ở chế độ dev |

Trên Windows cần thêm Visual Studio Build Tools (C++) và toolchain Rust MSVC.

### Cài đặt phụ thuộc

```sh
uv sync --extra dev          # engine + công cụ dev (ruff, mypy, pytest)
pnpm install                 # UI
```

Các extra tuỳ chọn của engine: `ocr`, `asr`, `separation`, `tts-local` (ví dụ `uv sync --extra dev --extra ocr`).

### Chạy app ở chế độ dev

Bản debug dùng engine từ mã nguồn thông qua biến `FRAMEFLOW_SIDECAR_CMD` (một mảng argv dạng JSON):

```sh
FRAMEFLOW_SIDECAR_CMD="[\"uv\",\"run\",\"--project\",\"$PWD\",\"python\",\"-m\",\"frameflow.sidecar\"]" \
  pnpm --filter desktop tauri dev
```

Engine tự chạy job worker (tải video, cài model, xử lý, render); đặt `FRAMEFLOW_JOB_WORKER=0` nếu muốn tắt. Chỉ chạy giao diện trên trình duyệt (không có engine): `make ui-dev`.

### Quy ước

- Mỗi route API là hàm `def` đồng bộ, dùng `ERROR_RESPONSES` và phạm vi project như các route có sẵn.
- Khi đổi schema API, chạy `make api-types` để sinh lại kiểu TypeScript; không sửa tay `openapi.json`/`schema.d.ts`.
- Test không được gọi API trả phí hay tải model thật.

---

## Kiểm tra và test

```sh
make check
```

`make check` chạy lần lượt:

| Target | Nội dung |
| --- | --- |
| `engine-lint` | `ruff check` |
| `engine-typecheck` | `mypy` |
| `engine-test` | `pytest` (engine) |
| `packaging-test` | test đóng gói |
| `api-types-check` | sinh lại kiểu API và báo lỗi nếu khác với bản đã commit |
| `ui-typecheck`, `ui-lint`, `ui-test` | `tsc`, `eslint`, `vitest` |
| `rust-test` | `cargo test` cho shell Tauri |

Một số test thật (gọi Ollama…) chỉ chạy khi bật biến môi trường, ví dụ `FRAMEFLOW_TEST_OLLAMA=1`.

---

## Đóng gói bản cài

macOS (Apple Silicon):

```sh
make bundle TARGET=aarch64-apple-darwin
make verify-bundle TARGET=aarch64-apple-darwin \
  RESOURCES="apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/macos/FrameFlow.app/Contents/Resources"
```

File DMG nằm tại `apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/dmg/`.

`make bundle` sẽ tải các công cụ đã ghim, dựng runtime Python (kèm OCR, ASR, tách nhạc, F5-TTS) rồi build Tauri, nên lần đầu mất khá lâu và cần nhiều dung lượng. Windows (`x86_64-pc-windows-msvc`) có quy trình riêng trong [`docs/phase-1-release-checklist.md`](docs/phase-1-release-checklist.md).

---

## CLI `frameflow`

Engine có CLI (bản cài kèm sẵn trong resources của app; khi dev dùng `uv run python -m frameflow`).

> Khi chạy từ mã nguồn, CLI mặc định dùng thư mục dữ liệu `FrameFlow` (ví dụ `~/Library/Application Support/FrameFlow`), **khác** với thư mục của app desktop. Để dùng chung project và preset với app, hãy trỏ tới thư mục của app: đặt `FRAMEFLOW_APP_DATA="$AD"` hoặc truyền `--app-data "$AD"` (với `run`, `cleanup`, `relocate-project`).

| Lệnh | Mục đích |
| --- | --- |
| `doctor` | In báo cáo chẩn đoán dạng JSON; thoát với mã 1 nếu có lỗi |
| `migrate` | Chạy migration cơ sở dữ liệu (`make migrate APP_DATA=…`) |
| `run` | Chạy một batch không cần giao diện: `run --project <project> --preset "<tên preset>" [--app-data "$AD"] <link/file…> [--render-ready]` (`--preset` nhận **tên** preset trong cơ sở dữ liệu đang dùng) |
| `cleanup` | Dọn các file trung gian không còn được dùng |
| `relocate-project` | Cập nhật đường dẫn sau khi di chuyển thư mục project (tắt app trước) |
| `acceptance` | Công cụ chỉ đọc để thu thập bằng chứng nghiệm thu |

---

## Dữ liệu, sao lưu và bảo mật

- Thư mục dữ liệu app (`$AD`):
  - macOS: `~/Library/Application Support/app.frameflow.desktop`
  - Windows: `%APPDATA%\app.frameflow.desktop`
- Cơ sở dữ liệu `$AD/frameflow.db`, log ở `$AD/logs`, file tạm ở `$AD/tmp`, cookie nền tảng (đã mã hoá) ở `$AD/credentials/<nền tảng>.cookies.enc`. Video, kết quả trung gian và file render nằm trong **thư mục của từng project**.
- **Sao lưu**: tắt FrameFlow rồi sao chép `frameflow.db*` (gồm cả file WAL/SHM), thư mục `$AD/presets/` (file đính kèm của preset: giọng mẫu, ảnh watermark, font) và toàn bộ thư mục project; khi khôi phục cần trả lại đủ cả ba.
- Khoá API được lưu trong keychain của hệ điều hành; cookie nền tảng được mã hoá bằng khoá giữ trong keychain, bản giải mã chỉ tồn tại tạm thời trong `$AD/tmp/credentials` khi tải.
- **Không** đưa cookie, khoá API, video hay dữ liệu nghiệm thu vào repo.

---

## Tài liệu

| Tài liệu | Nội dung |
| --- | --- |
| [`docs/frame-flow-phase-1-design.md`](docs/frame-flow-phase-1-design.md) | Thiết kế tổng thể Phase 1 |
| [`docs/superpowers/plans/`](docs/superpowers/plans/) | Kế hoạch triển khai chi tiết M1–M8 và kế hoạch mới nhất (provider local + thiết lập từng video) |
| [`docs/superpowers/specs/`](docs/superpowers/specs/) | Đặc tả (ví dụ provider local) |
| [`docs/phase-1-feasibility-results.md`](docs/phase-1-feasibility-results.md) | Kết quả kiểm chứng khả thi (OCR, ASR, TTS, đóng gói…) |
| [`docs/phase-1-operations.md`](docs/phase-1-operations.md) | Vận hành: cài/gỡ, chẩn đoán, yt-dlp, di chuyển project, sao lưu |
| [`docs/phase-1-release-checklist.md`](docs/phase-1-release-checklist.md) | Checklist build và nghiệm thu trên Mac/Windows |
| [`docs/phase-1-acceptance-report.md`](docs/phase-1-acceptance-report.md) | Bảng kết quả nghiệm thu |
| [`docs/phase-2-backlog.md`](docs/phase-2-backlog.md) | Việc để dành cho Phase 2 (ví dụ đăng tự động lên nền tảng) |

---

## Lưu ý sử dụng

- FrameFlow là công cụ cá nhân. Bạn tự chịu trách nhiệm về quyền sử dụng nội dung tải về và đăng lại; app không vượt qua các cơ chế kiểm soát truy cập của nền tảng.
- Chưa có trong Phase 1: tự động nhận diện vùng phụ đề, nhiều giọng theo từng người nói, xuất nhiều ngôn ngữ, tự động đăng lên Facebook/TikTok.
