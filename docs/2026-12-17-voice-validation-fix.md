# Generate voice và reference tiếng Việt — 17/12/2026

Tiếp tục lỗi được báo trong thread `01a283a7-ad6b-7b62-bbb5-bae031d46d7e`:
approve toàn bộ Vietsub rồi bấm Generate voice nhận “Check the highlighted fields”.
Thread trước đó cũng báo clip reference và transcript đúng bị từ chối.

## Nguyên nhân và sửa

`generateAllVoices` gửi `segment_ids: null`, nhưng `VoiceRequest` yêu cầu một
danh sách UUID. FastAPI từ chối request trước khi chạy handler. Luồng này giờ
lưu editor, lấy ID từ trạng thái editor đã lưu, chọn các dòng bật voice có bản
dịch không rỗng và gửi danh sách cụ thể. Không có dòng phù hợp thì báo rõ lỗi,
tránh vô tình gửi `[]` (API dành giá trị này cho refit/reassemble).
Lỗi API khi enqueue cũng hiển thị chi tiết field thay vì chỉ thông báo chung.

Kiểm tra reference cũ giới hạn 5,5 token/giây dựa trên regex từ. Tiếng Việt
tách âm tiết bằng khoảng trắng; tỷ lệ này không chứng minh transcript sai.
Đã bỏ điều kiện chặn theo tốc độ ở cả upload và TTS dùng reference đã lưu.
Giữ kiểm tra audio hợp lệ, thời lượng 3–15 giây, transcript bắt buộc/tối đa
500 ký tự, chuẩn hóa WAV và đối chiếu hash reference.

Điều này sửa nhận định trong phiên trước: chỉ từ 107 token trong 13,82 giây
không thể kết luận transcript không khớp. Không dùng ngưỡng tốc độ để ép người
dùng thay transcript đúng. Việc xác nhận lời đọc trùng transcript cần bằng
chứng audio; lượt này không khẳng định chất lượng nghe hoặc sự trùng khớp đó.

## Kiểm tra

- Trước sửa: test Generate voice thất bại vì nhận `null`; test upload với
  transcript người dùng thất bại 422; test TTS với reference đọc nhanh vào
  `waiting_review` thay vì hoàn thành.
- Sau sửa: 75 editor UI tests pass; 328 localization tests pass, 2 skipped;
  14 reference upload/integration tests pass (39 pass, 1 skipped khi chạy
  reference và F5 cùng nhau).
- Chính MP3 `male-voice-sample-cut_TK8lEjJq.mp3` qua hàm upload thật:
  accepted, WAV 13.820 ms, giữ nguyên transcript 361 ký tự. Không sửa file gốc
  hoặc cấu hình project đang chạy.
- Ruff và mypy hai module backend pass; TypeScript pass trong build frontend;
  ESLint hai file UI đã sửa pass.

Artifact và bằng chứng đóng gói nằm trong
`/Users/buibatruong/.codex/artifacts/frameflow/2026-12-17-voice-validation-fix/`.
Bundle mới cần chứa cả sửa này và recipe F5 v2 (NFC/chữ thường) đã có trong
workspace từ phiên trước. Không thay app đang chạy hoặc ghi vào database người dùng.

Đã build xong và giao `FrameFlow.app` trong thư mục artifact trên. Năm module
runtime (reference, TTS handler, F5 engine, identity, provider) khớp byte với
mã nguồn đã kiểm thử; chữ ký ad-hoc được xác minh. Smoke đầu chạm timeout 60
giây trước readiness. Chạy lại với budget 180 giây: sidecar ready, health/doctor
pass, thoát sạch exit 0, không có problems. Lưu cả hai kết quả trong
`bundle-verification-first.json` và `bundle-verification.json`.
