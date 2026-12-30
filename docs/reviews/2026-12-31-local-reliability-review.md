# Rà soát sau v1.2.17 — bản thử cục bộ

Phạm vi: `46d560b..c7ea42d` và các sửa tiếp theo trên nhánh
`claude/continue-previous-work-102b8a`. Đây không phải bản phát hành.

## Tình trạng các mục bàn giao

| Mục | Đã làm | Kiểm chứng và giới hạn |
| --- | --- | --- |
| Review thay đổi v1.2.17 | Đã rà AI/retry, scheduler, audio/caption preview/export, download, thumbnail và chuyển thư mục; sửa các lỗi bên dưới | Test cục bộ; chưa chạy Windows hoặc proxy AI thật |
| Tăng tốc OCR | Xử lý tối đa hai frame CPU song song, giữ thứ tự chọn vùng chữ; mỗi lời gọi mượn một wrapper RapidOCR riêng vì detector có trạng thái thay đổi | Không đổi model, fps, tiền xử lý, ngưỡng hay thuật toán ghép chữ/hộp; đo đầy đủ `run_ocr` bên dưới |
| ASR | Đã rà đường chạy và điều kiện đo | Chưa tối ưu: thiếu model CT2 mặc định và runtime; không thay model khác để tuyên bố nhanh hơn |
| Replay tool sau mất checkpoint | Bỏ `set_caption_regions`, `set_subtitle_layout`, `record_review` khỏi danh sách tự chạy lại | Test crash sau commit; trạng thái không chắc chắn cần xem xét để tránh ghi đè thao tác đã hoàn tất |
| Câu trả lời AI bị cắt | Giữ token usage trước khi phân tích; từ chối tool Anthropic dở dang; prompt hồi phục đúng evidence batch | Test ba giao thức, tính usage khi retry hoặc tạm dừng; không gọi API trả phí |
| Câu chữ retry UI | Kiểm tra và thêm test cho `MODEL_OUTCOME_UNKNOWN`, `RUN_INTERRUPTED`, `MODEL_INVALID_RESPONSE` | Các lỗi này không dùng lời báo “không kết nối được API” |
| Phân loại lỗi tải | Retry curl 18/35/52/92, response kết thúc sớm và WinError 10052; không retry lỗi chứng chỉ | Không tắt TLS verification; giữ giới hạn 10 lần retry đã có |
| Bản dịch giống hệt được gửi lại | Ghi nhận field `translated_text` có mặt trong lệnh, tránh đánh dấu stale sai | Test invalidation khi lệnh gửi lại cùng giá trị |
| TTS bị gián đoạn | ID candidate theo job + utterance; tiếp tục từ candidate đã lưu; kiểm tra quyền ghi trong transaction xuất track cuối | Test dừng giữa hai utterance và hủy ngay trước transaction cuối; vẫn có thể còn artifact mồ côi nếu crash trước khi lưu candidate |
| Heartbeat | Thử lại sau khoảng 1 giây khi SQLite bận hoặc lỗi tạm thời | Test chu kỳ heartbeat; không nới lease hoặc bỏ fence |
| Nhãn chờ download | Giữ trạng thái sau reload và không hiển thị giờ retry đã qua | Test UI reload/timer |
| Nhãn âm thanh gốc | Ẩn khi mute hoặc volume bằng 0 | Test UI; chưa nghe lại video người dùng |
| Thumbnail và move | Decode ảnh thật để phát hiện JPEG hỏng; move chặn repair mới, yêu cầu repair đang chạy đóng file và chờ tối đa 5 giây | Test luồng chuyển thư mục/repair, không có máy Windows để tái hiện file lock thật |
| Số download mỗi nền tảng | Đã cân nhắc, chưa thêm cap cố định | Chưa có log 429 chứng minh cần giảm từ 8 slot chung. Giữ throughput hiện có; lỗi rate limit vẫn dùng backoff đã có |
| MP3 gateway và recap timeout | Custom OpenAI-compatible gateway dùng WAV cho evidence mới; official OpenAI và Gemini giữ MP3; recap đặt timeout 300 giây | Test giao thức và recap; checkpoint cũ đã chứa MP3 và proxy thật chưa được xác minh |
| Hai bug Windows | Thêm log native media tối đa 64 KiB; test cấp quyền file tại đường dẫn Unicode sau relocation; cập nhật backlog | Chưa kết luận sửa xong lỗi delete treo hoặc mất thumbnail/preview trên Windows |
| Mac selftest | Đang đóng gói riêng với identifier riêng, dựng lại Python runtime trước Tauri | Không thay app selftest v1.2.16 hay dữ liệu của nó |

Một lỗi scheduler bổ sung đã sửa: lane tổng không được nhận proxy thứ hai khi lane prep đã giữ proxy.
Preview cũng giữ khoảng trống giữa các vùng nền phụ đề giống bản xuất, thay vì tự nối khoảng trống 40 ms.

## Đo OCR và giới hạn hiệu năng

Clip tổng hợp 720 × 1280, mỗi clip 40 giây, lấy 2 fps (80 frame), model RapidOCR theo catalog
đã kiểm SHA, CPU budget 4 thread/job. Đo bao gồm decode, inference và ghép outcome của `run_ocr`;
không bao gồm AI, ASR, tách giọng, TTS hay render. Baseline là code tại `c7ea42d`, process mới cho mỗi lượt.
Script và kết quả thô nằm trong `work/ocrspeed/` (không commit).

Kết quả ba clip: static 18,82 → 13,92 giây (-26,0%), moving 18,10 → 14,92 giây (-17,6%),
mixed 17,85 → 13,33 giây (-25,3%); tổng 54,77 → 42,17 giây (-23,0%). Cả 240/240 frame
giữ nguyên outcome, chữ, hộp, cue, keyframe và track; confidence lệch tối đa 1,53 × 10⁻⁷.
RAM đỉnh tăng 488–498 MiB lên 659–678 MiB (+tối đa 190 MiB).

`make bundle-runtime TARGET=aarch64-apple-darwin` đã chạy thành công và dựng lại runtime Python
trước khi đóng gói. Kết quả là wheel `frameflow-1.2.10` trong thư mục build local; đây chỉ là
artifact selftest của nhánh, không phải phát hành.

ASR mặc định khi chọn `asr`/`hybrid` dùng faster-whisper large-v3-turbo; macOS dùng CPU int8.
Hybrid chạy ASR rồi OCR nối tiếp. Model được băm kiểm tra và nạp lại theo job. Đây là các điểm cần đo
riêng trước khi thay cách cache hoặc chạy song song. Máy hiện tại thiếu model CT2 khoảng 1,62 GB
và runtime tương ứng; các clip OCR cũng không có tiếng nói. Chưa có benchmark ASR so sánh được.

Không dùng ước tính cũ “36 → 22 phút” làm kết quả đo. Chưa chứng minh được mục tiêu 20–50 video/ngày
trên video, proxy AI và cấu hình Windows thực tế của người dùng.

## Cần lấy từ Windows

Chi tiết trong `docs/backlog-windows-bugs.md`. Cần phiên bản app, thời điểm và múi giờ;
`sidecar-stderr.log`, `sidecar.log`, và với bản có chẩn đoán native: `desktop-media.log`.
Với delete treo: lấy log sau khoảng một phút để tìm bước cuối cùng. Với media mất sau mở dự án:
cần đường dẫn cũ/mới đã che thông tin riêng nhưng giữ Unicode, ổ đĩa và khoảng trắng; nếu native grant
thành công, cần trạng thái HTTP/content type và lỗi decode của asset request từ diagnostic build Windows.
Chỉ kiểm tra database từ bản sao.

## Xác nhận cuối

Các lệnh kiểm tra engine, packaging, UI, Rust, ruff, mypy, tsc, eslint và API schema đã hoàn tất;
chi tiết số lượng được ghi trong phản hồi bàn giao. Không push, tag hoặc phát hành.
