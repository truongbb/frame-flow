# Bàn giao FrameFlow — 20/12/2026

## Bản app đang dùng

- App: `/Users/buibatruong/.codex/artifacts/frameflow/2026-12-19-ai-resume/FrameFlow-resume.app`.
- Nhánh mã: `codex/ai-gemini-workflow`.
- App dùng dữ liệu hiện có; dữ liệu thử mới nằm trong project `QA handoff 20-12`.
- Đã sao lưu SQLite trước khi thử vào
  `/Users/buibatruong/.codex/artifacts/frameflow/2026-12-20-runtime-fix/before-smoke-test.sqlite3`.

## Sửa lỗi runtime

Bộ cài engine tùy chọn trước đây gọi `sys.executable`. Nay bootstrap truyền đường dẫn
Python từ manifest đã xác thực xuống bộ cài. Bản PBS/uv dùng đúng Python của bundle;
bản PyInstaller không chạy sidecar như một trình thông dịch để gọi pip.
Giữ nguyên test kiến trúc cấm gọi `sys.executable` ngoài các module được phép.

Kiểm tra sau sửa:

- Engine: **1544 passed, 22 skipped**, không deselect test runtime.
- Packaging: **92 passed**, gồm đường dẫn Python macOS/Windows và chặn pip qua sidecar PyInstaller.
- Ruff và mypy cho các module runtime đã sửa: qua.
- Wheel mới đã cài vào app; chữ ký `codesign --verify --deep --strict` qua.
- Đã kiểm tra Python trong app thực sự nạp mã mới.
- UI sau sửa trang Duyệt: **404 passed**, TypeScript, ESLint file đã sửa và Vite build qua;
  native release build qua, đã cập nhật binary vào app và ký lại.

## Lỗi phát hiện thêm khi chạy app

Mở trang Duyệt khi AI chưa xong từng làm trạng thái và nút Render final bị giữ cũ.
Trang nay nạp lại source, run, tóm tắt và preview mỗi 2 giây khi AI đang xử lý;
dừng polling khi run hoàn tất hoặc dừng chờ duyệt. Test mô phỏng run đang chạy →
hoàn tất và preview mới xuất hiện đã tái hiện lỗi trước sửa, rồi qua sau sửa.

## Cách sử dụng

### Chuẩn bị một lần

1. Mở **Settings → AI Connections** để chọn connection đã cấu hình và kiểm tra kết nối.
2. Trong **Settings → Workflow**, chọn chế độ mặc định và AI connection.
   `AI auto` phù hợp khi muốn AI làm toàn bộ bản nháp. Video dài có thể cần tăng tổng
   lượt; lượt thử 2 phút 21 giây trước đó dùng 75 lượt, vượt mặc định 40.
3. Mở **Presets → Demo** hoặc tạo preset của bạn. Chọn giọng mẫu và transcript đúng
   nội dung file giọng. Mẫu Demo hiện dùng đoạn 4,95 giây. Lưu preset trước khi dùng.

### Xử lý một video

1. **Projects → New project**: đặt tên và chọn thư mục lưu.
2. Mở project → **New batch**. Dán link hoặc **Add video files…**; có thể chọn preset
   trong **Pre-fill setup**. Bấm **Download all** để nhập/tải và chuẩn bị video.
3. Mở video → **Setup**, chọn chế độ:
   - **Manual**: code chạy OCR → dịch → voice; bạn tự kiểm tra và chỉnh.
   - **AI review**: code làm bản nháp; AI sửa và kiểm tra, dừng ở preview.
   - **AI auto**: AI tự gọi các bước xử lý, chọn thông số và giọng, dừng ở preview.
4. Điền **Ghi chú cho AI**, đọc lại nội dung ô trước khi bắt đầu. Ví dụ:
   “Dịch sang tiếng Việt tự nhiên, giữ tên riêng, dùng giọng Demo, giữ nhạc nền,
   chỉ làm mờ một vùng phụ đề chính.” Bấm **Bắt đầu**.
5. Theo dõi ở **Editor → AI Workflow** hoặc **Logs**. Khi AI chạy, Editor khóa chỉnh
   sửa. Muốn sửa tay, dùng **Tạm dừng AI để sửa** và chờ run dừng.
6. Nếu hết lượt, mở **AI Workflow**, tăng tổng lượt rồi **Resume**. Không tạo lại video
   chỉ vì run hết lượt. Nếu yêu cầu model có kết quả không xác định, chỉ retry sau khi
   đọc cảnh báo khả năng tính phí lặp mà app hiển thị.
7. Khi run hoàn tất, mở **Duyệt**. Xem preview, nghe giọng, kiểm tra nghĩa, thời gian,
   vùng mờ và phụ đề. Muốn AI sửa tiếp, nhập yêu cầu cụ thể rồi bấm **Yêu cầu AI sửa tiếp**.
8. Khi hài lòng, bấm **Render final**. AI không tự thực hiện bước xuất final này.
   Quay về batch; khi video hiện **Done**, bấm **Output** để mở kết quả.

### Sửa vùng phụ đề

1. Trong **Editor → Overlay**, bấm **Tính lại vùng sub**.
2. Vùng được tính từ dữ liệu OCR đã có, theo vị trí chữ gốc xuất hiện lâu nhất.
   Chỉ có một vùng phụ đề chính cho toàn video; chữ ở vị trí khác vẫn có thể còn hiện.
3. Kiểm tra vùng trong Editor; dùng **Undo** nếu cần, hoặc điều chỉnh vùng bằng tay.
4. Bấm **Save**, sau đó **Render preview** và xem lại bản render.
   Lưu thay đổi bố cục không đổi nội dung câu sẽ giữ voice AI hiện hành.

## Kết quả chạy thực tế

- Project: `QA handoff 20-12`, batch: `AI auto smoke 25s`.
- Video: clip 25 giây cắt từ video demo tiệm bánh, nhập như một nguồn mới qua giao diện.
- Source: `b67c5287-756a-4cc7-a1b5-0285e9622eb9`.
- AI run: `e0640623-bf11-44ad-a21b-2167586aef03`, **completed**, **19/40 lượt, 0 repair**.
  Thời gian từ khởi tạo đến AI hoàn tất: **7 phút 34 giây**; usage ghi nhận
  **546.835 input tokens, 24.839 output tokens** (571.674 tổng).
- Luồng thật: nhập file → proxy → hybrid OCR/ASR → tách nhạc → chọn giọng Demo 4,95 giây
  → sửa/dịch **7 câu** → lập **5 đoạn lời đọc** → TTS → render preview → AI review.
- Đã mở và phát preview trong app, xác nhận player có thời lượng 25 giây và chạy tiến độ.
- Đã bấm **Render final** trong Duyệt; job `b5698da5-fa58-49c9-accd-d302a3bd108b` hoàn tất.
- Sau khi cài binary mới và khởi động lại, app kết nối engine; batch hiện **Completed**,
  video hiện **Done**, tất cả bước xử lý hoàn tất và có nút **Output**.
- File final: `/Users/buibatruong/.codex/artifacts/frameflow/2026-12-20-runtime-fix/qa-project/outputs/b67c5287-756a-4cc7-a1b5-0285e9622eb9/1999da51-6441-4e94-a860-20171d69641a/1/video.mp4`.
- Final: **720×1280, H.264 + AAC stereo 48 kHz, 25,000 giây, 19.775.543 byte**.
  Giải mã toàn file không lỗi. Đã xem contact sheet và khung 24 giây: sub giữa vùng mờ,
  dòng dài xuống hai dòng, không tràn khung tại các mẫu đã kiểm tra.
- Bằng chứng media ở thư mục `/Users/buibatruong/.codex/artifacts/frameflow/2026-12-20-runtime-fix/`:
  `final-contact-sheet.png`, `final-24s.png`, `media-validation.json`, `final-audio-asr.json`.

### Giới hạn và điểm cần nghe lại

- Phiên Codex này không hỗ trợ audio input, nên chưa có kiểm âm thủ công.
  ASR độc lập từ file final nhận đủ nội dung tiếng Việt của 5 đoạn đọc; riêng
  **“bánh mì”** được ASR nhận thành **“bánh bì”**. Cần nghe đoạn khoảng 16–19 giây để
  phân biệt lỗi phát âm với lỗi nhận dạng. Không coi ASR là kết luận về độ tự nhiên của giọng.
- Audio giải mã có peak **+0,04 dBFS**, 1 sample ở/trên full scale, RMS **−16,30 dBFS**;
  đây là số đo tín hiệu, không phải kết quả nghe kiểm âm.
- Logs có cảnh báo `faster-whisper failed to initialise: ValueError` ở lựa chọn backend đầu;
  sau đó ASR chạy tiếp và job extraction hoàn tất.
- Bài thử này xác nhận luồng **AI auto với file local 25 giây**. Không suy rộng sang mọi
  video dài, tải link hoặc kiểm thử thực tế đầy đủ cho Manual/AI review.
- Player duyệt voice theo từng subtitle trong Editor vẫn thuộc luồng voice thông thường;
  khi AI gộp nhiều subtitle thành một đoạn đọc, nên kiểm tra voice qua preview ở **Duyệt**.
