# Workflow modes: chạy thử thật (20/12/2026)

App: `FrameFlow-resume.app` (bản cài từ worktree `codex/ai-gemini-workflow`, chưa commit).
Video: batch 2 của project `demo-rednote`, source `fdc7321c` (秋天的面包店…, 2:21).
Chế độ: AI auto (theo mặc định trong Settings → Workflow), AI connection Gemini.

## Kiểm tra giao diện

| Màn | Kết quả |
|---|---|
| Settings → Workflow | Ba ô AI connection / Lượt tối đa / Repair tối đa thẳng hàng. Thẻ chế độ tách tên và mô tả. |
| Sidebar Settings | Có mục Workflow. |
| Preset mới | Chọn được file giọng và nạp transcript từ .txt trước khi Save. Thanh Save dính đầu trang khi cuộn. Form chia 2 cột. |
| Player reference | Không còn "Error". Phát được khi cửa sổ app ở phía trước (00:13 với bản 13,8 s, 00:04 với bản mới). Khi cửa sổ bị che, WebKit không tải metadata (hiện 00:00); đó là hành vi của WebKit, không phải lỗi app. |
| Preset Demo | Đã thay reference bằng `male-voice-sample-2cau-4.95s.wav` qua UI (asset `e50799aa`, transcript 112 ký tự nạp từ .txt). |
| Video card | Pill chế độ "AI auto" và pill trạng thái hiển thị. |
| Video Setup | Thẻ chế độ, "Theo mặc định (AI auto)", ô ghi chú, nút Bắt đầu, khối "Thông số AI đã chọn". |

## Run 1: `7d9ef5be` (đã hủy)

- AI gọi: `run_extraction` (hybrid) → `run_separation` → `select_voice_reference` → `run_extraction` (asr) → `set_subtitle_layout`.
- Cả 2 lần trích sub hỏng: `TypeError: open() got an unexpected keyword argument 'metadata_errors'`.
  faster-whisper 1.2.1 gọi `av.open(..., metadata_errors=...)`, PyAV 19.1.0 không còn tham số đó.
  Mọi job ASR/hybrid trên bản cài này đều hỏng, có từ trước thay đổi workflow modes.
- AI chọn giọng `55b62073` (bản 13,8 s cũ), vì thư viện liệt kê cả file đã bị thay trong preset.
- Run dừng ở `waiting_review` ("The latest repair did not resolve the reported issues"). Đã hủy để chạy lại sau khi sửa.

## Sửa trong lúc chạy thử

1. **ASR**: adapter faster-whisper tự đọc WAV 16 kHz mono PCM16 thành float32 và đưa mảng vào `transcribe`,
   không qua bộ giải mã PyAV của faster-whisper. Đã chạy thật trên runtime của app: 30 s audio → 9 câu trong 4,6 s.
2. **Thư viện giọng**: chỉ gồm reference đang được chọn của mỗi preset; file đã bị thay không còn được đề xuất.
3. **Trạng thái video**: video AI auto chưa cấu hình giờ là `ready_to_start` (trước là "Needs setup").
   Video chỉ mới tải/proxy xong không còn bị tính "Ready to render".
4. **Trang Duyệt**: "Render final" khóa khi run chưa xong hoặc chưa có preview, kèm dòng giải thích.
   Ô "Ghi chú cho AI" hiển thị đủ rộng.

Kiểm thử sau khi sửa: engine 1529 passed, 22 skipped (bỏ qua test runtime vốn fail từ trước); UI 401 passed; `tsc` sạch.

## Run 2: `7f614c84` (hoàn tất, chờ duyệt)

- Chọn đúng giọng 4,95 s (`e50799aa`), tách nhạc (`background_only`), trích sub hybrid (OCR + ASR) thành công.
- Hết 40 lượt khi mới đối chiếu bằng chứng (chưa dịch, chưa lập lời đọc). Resume với 120 lượt.
- Lần sửa sub đầu bị từ chối 2 lần: `draft_id` "draft_latte" thay vì `draft:latte`, nhưng lỗi trả về không nói rõ. Đã sửa (xem dưới), sau đó AI sửa sub và dịch xong.
- Preview đầu tiên treo ở frame 0 suốt 11 phút: 62 vùng mờ (keyframe) lồng `split` nối tiếp. Đã sửa (xem dưới).
- Kết thúc ở lượt 75, 4 lần repair: 27/27 câu đã dịch, 2 lần TTS, 2 lần render preview, AI tự kiểm tra preview.
- Lượng dùng: 9,22 triệu token đầu vào, 146 nghìn token đầu ra. Rất cao, chủ yếu do bằng chứng (frame, audio) gửi lại mỗi lượt.

## Sửa thêm trong lúc chạy run 2

5. **Lỗi lệnh sửa sub trả cho AI**: liệt kê lệnh số mấy, trường nào sai và mẫu đúng (`draft:<tên>`); mô tả tool và ví dụ trong `command_schema` đã đúng mẫu.
6. **Render treo với nhiều vùng mờ**: mọi vùng mờ tách từ một `split` duy nhất. 62 vùng: trước đây không ra nổi 1 frame, nay 10 s video render trong 12,5 s.

## Một vùng sub cho mỗi video (người dùng chốt 20/12)

Thử trước cách đặt sub theo vị trí chữ gốc từng câu; người dùng thấy quá nhiều vùng mờ và chọn
cách đơn giản hơn. Cách đặt từng câu đã được gỡ.

- Khi trích sub xong, hộp phụ đề chuyển về **vùng chính**: vị trí chữ gốc hiện lâu nhất (gom
  keyframe OCR theo tâm dọc, chọn nhóm có tổng thời gian dài nhất). Vùng rộng tối thiểu 90%,
  cao tối thiểu 8%, có lề quanh chữ.
- Sub Việt của **mọi câu** hiện trong vùng chính. Chữ Trung ở chỗ khác không mờ, không che,
  nhưng vẫn được dịch và lồng tiếng.
- Chỉ vùng chính bị làm mờ, bật trong lúc có chữ gốc ở đó hoặc có câu Việt đang hiện, nới
  0,5 s hai đầu (OCR lấy mẫu 2 lần/giây); các khoảng sát nhau được gộp.
- Preview trong Editor khớp render vì chỉ còn một hộp cố định.
- AI: mô tả tool và prompt nói rõ giữ hộp vùng chính, mask chỉ cho logo/watermark tĩnh; mask AI
  thêm mang `origin: "ai"` và được thay thế ở lần gọi sau; AI bị từ chối nếu phủ mask lên vùng chữ.
- Lưu Editor không đổi nội dung câu nào giữ voice của AI là hiện hành.
- Run `bd895769` ("Yêu cầu AI sửa tiếp"): 14 lượt, không repair: lưu speech plan, tạo voice,
  render và tự kiểm tra preview.
- Sub Việt nằm **giữa** hộp theo chiều dọc (`\an5`), không còn sát cạnh dưới.
- Gom nhóm vị trí chịu được nhiễu: so với tâm trung bình của nhóm theo chiều cao trung vị,
  bỏ các hộp OCR cao bất thường khi tính vùng. Trước đó một hộp nhiễu cao 26% kéo vùng của
  video batch 2 thành y 0,11–0,89. Dữ liệu thật được giữ làm test
  (`tests/engine/data/caption_keyframes_bakery.json`).
- Nút **"Tính lại vùng sub"** trong Editor (tab Overlay): gọi `GET /sources/{id}/subtitle-region`,
  áp vùng nhận diện vào bản nháp (Undo được), bấm Save để lưu. Lưu này không làm voice AI cũ đi.
- Khi đã nhận diện được vùng, `set_subtitle_layout` của AI giữ vùng đó, bỏ qua hộp AI tự chọn.
- Video batch 2 sau khi bấm nút: vùng y 0,69–0,78 (cao 8,2%), 44 khoảng chữ chính. Preview render
  trong app: `2026-12-19-workflow-modes-live-one-region.png`.

Kiểm thử cuối: engine 1543 passed, 22 skipped; UI 403 passed; `tsc` sạch.

## Còn ghi lại, chưa sửa

- Mặc định 40 lượt mỗi run không đủ cho AI auto với video 2:21 (run 2 dùng 75).
- TTS thường của Editor báo `TTS_OVERFLOW` cho video batch 2 (speech plan của AI thì không).

- Watermark và font phụ đề ở preset mới vẫn báo "Save the preset first to upload files" (cùng kiểu lỗi đã sửa cho giọng).
- Pill thứ 3 trên video card bị cắt khi card hẹp.
- Trang Video Setup chỉ dùng nửa trái màn hình.
- "Giọng đã chọn" trên trang Duyệt hiện tên file thay vì tên preset.
- Lỗi khởi tạo `faster-whisper failed to initialise: ValueError` ở lần thử thiết bị đầu tiên (sau đó chạy CPU bình thường).
