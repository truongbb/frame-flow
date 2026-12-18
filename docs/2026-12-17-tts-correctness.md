# Kiểm tra TTS đọc đúng sub — 17/12/2026

Video nghe thử cuối: [video.mp4](/Users/buibatruong/.codex/artifacts/frameflow/2026-12-17-tts-repair/video.mp4).
H.264/AAC, 720×1280, đúng 30 giây. Cả 11 cue bật voice, có audio ready,
không overflow. Whisper large-v3 nhận đúng toàn bộ từ của 11/11 đoạn audio
tách từ chính MP4 cuối, sau khi bỏ khác biệt hoa/thường và dấu câu.
Đây là kiểm tra ASR, chưa phải đánh giá nghe của con người.

Đã sửa adapter F5 để chuyển cả transcript mẫu và câu cần đọc sang NFC/chữ
thường, phù hợp với xử lý text của bản F5 tiếng Việt. Một phép thử giữ nguyên
reference/tốc độ 0,65 cho kết quả ASR từ 0/3 câu khớp thành 3/3 khi đổi xử lý
hoa/thường. Các câu thử là “Đây mới là hương vị mùa hè”, “À, thật là đáng yêu”
và “Đang cho gà con ăn”. Tốc độ mặc định trở về 0,65; phần hướng dẫn Settings
được cập nhật tương ứng. Recipe tăng lên v2 để audio từ cách xử lý cũ không
được tái sử dụng. NFE 32 và seed 42 được giữ nguyên.

Nguồn sửa nằm ở [engine.py](/Users/buibatruong/Documents/Projects/frame-flow/engine/frameflow/media/tts_local/engine.py),
[identity.py](/Users/buibatruong/Documents/Projects/frame-flow/engine/frameflow/media/tts_local/identity.py)
và [ProvidersSection.tsx](/Users/buibatruong/Documents/Projects/frame-flow/apps/desktop/src/features/settings/ProvidersSection.tsx).
Regression test kiểm tra text thực tế truyền vào inference và cache identity:
[test_f5_text.py](/Users/buibatruong/Documents/Projects/frame-flow/tests/engine/localization/test_f5_text.py).

Mẫu được chọn cho bản cuối dài 3,05 giây, gồm 2,55 giây từ audio nguồn đã có
trên máy và 0,5 giây im lặng cuối. [Audio mẫu](/Users/buibatruong/.codex/artifacts/frameflow/2026-12-17-tts-repair/reference-matched.wav)
đi kèm [transcript](/Users/buibatruong/.codex/artifacts/frameflow/2026-12-17-tts-repair/reference-matched.txt):

> Nhưng mình không tin đâu, cứ phải thử xem nó ngứa cỡ nào nhé.

Whisper turbo nhận khớp toàn bộ từ của mẫu này. Đã so sánh PCM từng byte để
xác nhận file reference được lưu trong project chính là audio đã kiểm tra;
transcript trong cấu hình frozen cũng trùng file text. Whisper large có một
sai khác ở mẫu: “cỡ” → “cớ”, nên không khẳng định mẫu đã được xác nhận bằng
nghe người thật hoặc đồng thuận tuyệt đối giữa mọi ASR.

Cue 2 tại 4,5–6,5 giây được diễn đạt lại từ “No rồi, thôi không ăn dưa.”
thành **“Tôi ăn no rồi, không ăn dưa.”**, giữ ý đã ăn no và không ăn dưa.
Cách cũ vẫn bị nhận thành “Nó” khi thử dấu ngắt câu và vài biến thể seed;
câu đầy đủ chủ ngữ/ngữ cảnh được nhận đúng. Chỉ cue này được sinh lại ở lượt
cuối; SHA-256 audio của 10 cue còn lại giữ nguyên. Cả sub hiển thị lẫn text
TTS của cue 2 đều là câu mới. Toàn bộ mốc thời gian giữ nguyên. Cue 2 được
fitting ở 1,003× để vừa 2 giây; 10 cue còn lại chỉ thêm im lặng, không tăng
tốc. Auto-shorten tắt trong project QA để giữ lời đã chọn.

| Kiểm tra bản cuối | Kết quả |
| --- | --- |
| Whisper turbo trên raw TTS | 11/11 cue khớp từ |
| Whisper turbo trên audio MP4 | 10/11; cue 8 nhận “gà” thành “cả” |
| Whisper large-v3 trên audio MP4 | **11/11 cue khớp từ**, gồm cue 8 |
| Voice bật / ready / overflow | 11 / 11 / 0 |
| Localization tests | 327 passed, 2 skipped |
| Settings UI tests | 15 passed |
| Ruff, mypy (2 module), TypeScript, scoped ESLint, diff whitespace | Passed |

ASR chạy cục bộ, ngôn ngữ `vi`, temperature 0, không dùng transcript kỳ vọng
làm prompt. Sai khác dấu thanh vẫn được tính là không khớp. Các kết quả ASR
giúp kiểm tra lời; chúng không bảo đảm âm sắc, độ tự nhiên hay mọi câu ở
video khác sẽ đạt chất lượng tương tự.

Bằng chứng nằm trong
[/Users/buibatruong/.codex/artifacts/frameflow/2026-12-17-tts-repair](/Users/buibatruong/.codex/artifacts/frameflow/2026-12-17-tts-repair):
`validation-asr.json`, `validation-large.json`, `validation-evidence.json`,
`reference-matched-provenance.json`, `tts-job.json`, `render-job.json`,
`vi.srt` và các script kiểm tra. Project và database QA được sao chép riêng.

Lượt sửa cuối: TTS job `0aac2ae9-ac7c-4e0a-9797-29ed5e1d5ca5`;
render job `c9d4081d-0e54-4f4e-a111-6e40c611ac78`;
snapshot `4f19585f-186f-40c3-856d-cfd30db3e930`.
Video dùng mã TTS đã sửa trong workspace với các thư viện của runtime app.
Bundle app đã gửi trước đó chưa được đóng gói lại với thay đổi này.
