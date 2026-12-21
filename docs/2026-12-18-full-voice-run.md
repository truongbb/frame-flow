# Chạy thật toàn bộ 67 cue và kiểm tra UI — 18/12/2026

Theo yêu cầu chạy toàn bộ video Demo / Batch 1:

- Source: `5733709f-fd49-48ae-9d1e-1ec323b67280`.
- Job: `60b168d4-58f1-4f57-a0ed-8b3aff931a7e`.
- Bấm Generate voice bằng UI native, 67/67 cue bật voice. Job bắt đầu
  `2026-12-17T23:28:48.109Z` (06:28:48 ngày 18/12 tại Việt Nam).
- Không sửa tay subtitle, timing, reference hoặc cấu hình tốc độ để chạy thử.
  Các bước fitting/auto-shorten vẫn theo cấu hình đã lưu của video.

## Phát hiện và sửa thêm trong lượt chạy

Sau khi điều hướng editor → batch → editor, bản trước mất job ID lưu trong
React state và hiện lại Generate voice dù job vẫn chạy. Editor giờ lấy job
TTS gần nhất từ source detail, tiếp tục track/poll nó khi mount lại và khóa
Gen khi job đang chạy. Bỏ qua các job `created` chưa được enqueue trong
chain để chúng không chặn thao tác.

Batch đã có progress trên thẻ, nhưng tổng Processing = 0 và nhãn video vẫn
Review. Nguyên nhân `compute_setup_status` ưu tiên bất kỳ waiting_review cũ
nào hơn job mới queued/running. Đã đổi ưu tiên cho job đang thực sự chạy.

Regression test trước sửa fail cho cả remount editor và trạng thái queued/
running cạnh lịch sử waiting_review. Sau sửa pass. Tổng kiểm tra:
196 UI tests (editor/jobs/sources), 36 backend tests (setup/localization API),
TypeScript, scoped ESLint, Ruff và diff whitespace pass. Một test điều hướng
SourceCard từng kiểm tra ngay sau request bất đồng bộ; đã dùng waitFor để
đợi điều hướng hoàn tất, rồi toàn bộ UI suite pass dưới tải F5.

## Kiểm tra UI thật

App giao bổ sung tại
`/Users/buibatruong/.codex/artifacts/frameflow/2026-12-18-full-67-qa/FrameFlow.app`.
Đã đối chiếu runtime với source và xác minh chữ ký.

Để không ngắt job đang chạy trong app `2026-12-17-voice-loading-fix`, mở app
mới song song chỉ để đọc trạng thái. Worker ban đầu vẫn giữ queue. Đây cũng
kiểm tra fallback polling khi event bus thuộc process khác.

Quan sát native AX và screenshot:

- Batch Running; Videos = 1; Processing = 1; thẻ video Processing;
  Voice In progress; bộ đếm Generating voice 9 / 67, elapsed khoảng 11 phút.
- Đi từ batch qua Open Translation vào editor: bộ đếm vẫn 9 / 67,
  nút Generating voice bị khóa, editor Saved. Không tạo job trùng.
- Audio từng cue đã xuất hiện trong inspector trong lúc các cue sau tiếp tục
  được xử lý. Một số cue quá ngắn để chứa lời đọc hiện needs_review; chờ
  giai đoạn fitting/auto-shorten và kết quả cuối trước khi kết luận.

## Bằng chứng

Thư mục artifact trên có `monitor.py`, `progress.jsonl`,
`segments-before-shortening.json`, `runtime-source-hashes.json` và wheel.
Monitor chỉ đọc database; ghi tiến trình và kết quả cuối vào artifact.
Không khẳng định 67 cue đã hoàn tất khi kết quả cuối chưa được ghi nhận.

## Máy ngủ trong lượt chạy

`pmset -g log` xác nhận nhiều chu kỳ Sleep/DarkWake/Wake, gồm Wake do lid/HID
lúc 07:57:25 +0700. Bộ đếm đi từ 21 cue lúc 06:56:51 lên 22 lúc 07:25:30,
rồi lại tạm ngưng theo máy. Vì vậy elapsed của lượt chạy bao gồm thời gian
host ngủ, không thể coi toàn bộ là thời gian inference.

Đã thêm guard `caffeinate -i` tạm thời, gắn với PID monitor để tự kết thúc
khi monitor kết thúc. Không sửa thiết lập điện năng lâu dài và không chặn
ngủ khi người dùng đóng nắp máy.

Sau cue 23, process app/worker ban đầu không còn, DB vẫn ghi running;
process giao diện kiểm tra còn hoạt động nhưng chưa sở hữu worker. Không
thấy crash report mới để kết luận nguyên nhân process đầu tiên thoát.
Đã đóng/mở lại app mới khi chỉ còn giao diện này, startup recovery tự nhận
job cùng ID và bắt đầu attempt 2 lúc 08:07:48. Audio/cache đã lưu được dùng
lại; bộ đếm khởi đầu 11/67 là các kết quả fitted còn hợp lệ, không có nghĩa
toàn bộ audio trước đó bị xóa. Lượt chạy tiếp tục được theo dõi.

Sau recovery đã quan sát lại UI native: batch Processing = 1; thẻ video
24/67 và 32%; điều hướng vào editor giữ đúng 24/67, 32%, nút Gen bị khóa,
editor Saved. Elapsed lúc này là khoảng 03:41 của attempt 2, không phải
tổng wall-clock từ đầu lượt chạy. Collector lưu cả hai mốc bắt đầu và toàn
bộ attempt history để tránh nhầm lẫn.
