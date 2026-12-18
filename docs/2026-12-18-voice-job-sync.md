# Voice job không kết thúc loading / danh sách batch không cập nhật

## Bằng chứng

Job TTS `9b3a3867-9c6c-4810-8206-442595983fe8` chuyển sang
`waiting_review / DEPENDENCIES_STALE` trong chưa đầy một giây, không phải
đang chạy TTS lâu. UI vẫn giữ trạng thái Generating voice.

Lúc bắt đầu kiểm tra có hai app: `2026-12-17-audio-review-app` và
`2026-12-17-voice-validation-fix`. Log startup của sidecar bản mới ghi
`Another worker owns the queue`. Event bus là cục bộ từng process: socket
của bản mới vẫn Live nhưng không nhận event do worker process khác phát.
Bản cũ sau đó đóng lúc 23:11:18. Sidecar còn lại không tự nhận worker lock
sau khi bỏ qua việc khởi động worker lúc startup; cần mở lại app.

Đối chiếu read-only latest request/checkpoint với database: 67/67 hash
subtitle khớp; settings và provider identities cũng khớp. Chưa chứng minh
được nguyên nhân kiểm tra stale bên trong process cũ tại thời điểm chạy.
Không vì thông báo chung này mà xóa bản dịch hoặc buộc dịch lại.

## Sửa

- SyncEngine kiểm tra lại các job đang theo dõi mỗi 15 giây, kể cả khi
  WebSocket đang Live. Dừng polling job khi completed/failed/cancelled/review;
  refetch các job đang track khi đổi project, giữ các scope/revision guards.
- Editor hiện lỗi của voice job đã dừng, kết thúc spinner và refresh dữ liệu
  audio khi nhận terminal/review snapshot qua HTTP, kể cả không có event.
  Refresh dùng cơ chế cũ có bảo vệ draft chưa lưu.
- BatchSources tải lại trang danh sách đang hiển thị mỗi 15 giây, ngoài
  cơ chế refetch qua event, để thẻ video hiển thị trạng thái thực của job.
  Timer được dọn khi unmount.

## Kiểm thử và đóng gói

Ba regression test đã fail trước sửa và pass sau sửa: job kết thúc không có
event; editor hiển thị lỗi/refresh audio; thẻ video chuyển running sang
review khi không có WebSocket event. 195 UI tests (editor/jobs/sources),
TypeScript và scoped ESLint pass. `git diff --check` pass.

App giao trong
`/Users/buibatruong/.codex/artifacts/frameflow/2026-12-17-voice-loading-fix/`.
Runtime được clone từ app đã kiểm tra ở lượt trước; binary native/frontend
được build lại với `--no-bundle`, chép vào clone và ký lại để tránh chép lại
toàn bộ Python runtime qua Tauri. Bản app cũ đang mở không bị ghi đè.

Script `check_real_tts.py` trong thư mục artifact sao chép database và đúng
file reference sang project riêng, chỉ bật voice cho một cue, rồi gửi request
thật và chạy F5 thật. Không sửa database, subtitle, audio hoặc app đang mở
của người dùng. Kết quả được lưu ở `real-tts/result.json`.

Kết quả F5 thật: job `completed`, không có error code/detail, cue được chọn
có voice `ready`. Đây là kiểm tra một cue trên dữ liệu sao chép, chưa phải
rerun toàn bộ 67 cue và không phải đánh giá chất lượng nghe của con người.

Bundle cuối đã đối chiếu runtime với source, xác minh chữ ký và smoke test:
sidecar ready, health/doctor pass, thoát exit 0, problems rỗng. Bằng chứng:
`bundle-verification.json`. Khi dùng bản sửa, đóng hẳn app hiện tại rồi mở
bản mới để worker được khởi động; bấm Generate voice để tạo job mới.
