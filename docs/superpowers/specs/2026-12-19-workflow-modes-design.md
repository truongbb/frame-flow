# Chế độ workflow: Manual · AI review · AI auto

Ngày: 19/12/2026. Trạng thái: thiết kế chờ duyệt (đã qua builder check).
Code nền: worktree `codex/ai-gemini-workflow` (`~/.codex/worktrees/frameflow-ai-gemini/frame-flow`).

## 1. Ý định và lý do

Hiện tại, OCR/ASR, dịch và TTS được chạy bằng chuỗi job cố định ("Start pipeline").
AI chỉ chạy khi người dùng mở tab **AI Workflow** trong Editor và bấm. Ở run thật
`323511a4…`, AI đã sửa lại cả 67 câu dịch, rồi gộp 67 câu thành 26 đoạn đọc.
Như vậy, phần lớn công sức của code bị làm lại.

Người dùng muốn mỗi video có **một chế độ chạy rõ ràng**, chọn mặc định trong Settings
và chọn lại được ở Setup của từng video:

| Chế độ | Ai làm bản nháp | Ai sửa/kiểm tra | Dừng ở |
|---|---|---|---|
| **Manual** | Code: OCR/ASR → dịch bằng provider → TTS | Người dùng | Như `auto_run_until` hiện tại |
| **AI review** | Code: OCR/ASR → dịch bằng provider | AI tự sửa sub/dịch, lập lời đọc, TTS, kiểm tra, render preview | Preview đã tự kiểm tra, chờ duyệt |
| **AI auto** | AI gọi OCR/ASR làm nháp | AI tự sửa, **tự dịch**, chọn mọi thông số, TTS, kiểm tra, render preview | Preview đã tự kiểm tra, chờ duyệt |

Video card hiện chế độ bằng pill. Luồng Setup và Review được làm lại để chỉ hiện những gì
chế độ đó cần.

## 2. Mục tiêu, ngoài phạm vi, điều cấm

**Mục tiêu**
- Chế độ mặc định trong Settings; ghi đè được theo từng video; hiện trên video card.
- Một nút bắt đầu duy nhất trên video. Chế độ quyết định cái gì sẽ chạy.
- AI auto bắt đầu được từ video chỉ mới tải về (chưa có subtitle).
- Một thanh tiến độ chung trên card và trang video, gồm cả job media lẫn AI run.
- AI auto tự chọn mọi thông số; giọng đọc chọn từ thư viện reference đã lưu.
- Ở AI review và AI auto, AI dừng khi đã đủ thành phần (sub, dịch, lời đọc, voice,
  preview đã tự kiểm tra) và **không render final**.

**Ngoài phạm vi**
- Tự render final ở bất kỳ chế độ nào.
- AI tạo hay nhân bản giọng mới.
- Viết lại chuỗi job hoặc OCR/ASR/TTS. Phải dùng lại các phần này.
- Đổi provider TTS hoặc thêm provider mới.

**Điều cấm** (vi phạm là thất bại, dù có "chạy được")
- Manual phụ thuộc vào AI connection, hoặc bị đổi hành vi so với hiện tại.
- AI auto vẫn chạy dịch bằng provider rồi để AI dịch lại, tức là lặp đúng lãng phí đang muốn bỏ.
- Mất kết quả đã lưu khi đổi chế độ hoặc khi run dừng/resume.
- Ghi đè lặng lẽ những gì người dùng đã sửa tay.
- Sinh voice bằng reference dài hơn 15 giây.

## 3. Ràng buộc từ code hiện tại

- Chuỗi job: `jobs/chains.py` (`chain_kinds`, `build_chain`, `start_batch`) chạy
  download → proxy → separate → extract → translate → tts → preview_render.
  Điểm dừng lấy theo `PresetValue.auto_run_until` (`none|extracted|voiced|preview_rendered`).
- AI run: `ai/runs.py:create_run` yêu cầu `connection_id` và `expected_editor_revision`.
  Coordinator ở `ai/coordinator.py`, tool ở `ai/tools.py`. `apply_segment_changes`
  cần active extraction có sẵn.
- AI hiện **không** có tool chạy OCR/ASR, chọn giọng, đặt vùng sub/che hay bật tách nhạc.
- Thư viện giọng: `preset_assets` kind `voice_reference`, có `transcript` (1–500 ký tự).
- F5 (`media/tts_local/engine.py`) truyền nguyên reference vào model. Reference 13,8 giây
  gây lẫn câu cuối của reference vào audio (đã kiểm chứng bằng ASR); 2 câu đầu (4,95 giây) cho audio sạch.
- Card: `features/sources/SourceCard.tsx` có pill trạng thái và dải 5 bước tính từ
  `pipeline-stages.ts`, chỉ dựa vào job.
- Settings: `features/settings/SettingsPage.tsx`, đã có mục AI Connections.

## 4. Các hướng đã cân nhắc

- **A (đã chọn).** Chế độ quyết định "Start" chạy gì; dùng lại chuỗi job và AI coordinator.
  Manual dùng chuỗi job như cũ. AI review chạy chuỗi đến dịch xong rồi tự mở AI run.
  AI auto chạy chuỗi đến proxy xong rồi AI run tiếp quản, với các tool mới.
  Một thanh tiến độ chung.
- **B (loại).** Mọi chế độ đều là AI run, Manual là kịch bản cố định. Phải viết lại
  chuỗi job và Manual phụ thuộc AI, trái điều cấm.
- **C (loại).** Giữ nguyên các nút, chỉ thêm nhãn và tự bấm AI sau chuỗi. Vẫn hai nơi
  theo dõi, và AI auto vẫn phải chờ dịch bằng code, đúng lãng phí đang muốn bỏ.

Người dùng chọn A.

## 5. Thiết kế

### 5.1 Dữ liệu

- `WorkflowMode = manual | ai_review | ai_auto`.
- **Mặc định toàn app**: setting `workflow.default_mode` cùng `workflow.ai_connection_id`
  (connection dùng cho các run tự khởi động), lưu như các setting app khác.
- **Theo video**: `source_videos.workflow_mode` (nullable, null = theo mặc định).
  Giá trị hiệu lực được chốt vào chuỗi/run lúc bấm Start. Đổi chế độ sau đó chỉ áp dụng
  cho lần chạy kế tiếp.
- Ghi chú cho AI theo video (`workflow_note`, ≤3000 ký tự), chuyển thành `goal` của run.
- Mỗi AI run ghi `mode` để UI và lịch sử biết run được mở theo chế độ nào.

### 5.2 Bắt đầu theo chế độ

Một endpoint start dùng chung (mở rộng start của chuỗi hiện tại):

- **manual**: hành vi hiện tại, không đổi.
- **ai_review**: chuỗi chạy tới `translate` (tách nhạc theo preset). Khi job translate
  của chuỗi đó hoàn tất, engine tạo AI run (`mode=ai_review`, connection mặc định, goal
  "review/sửa sub và bản dịch theo frame/audio → lời đọc → TTS → kiểm tra → preview").
  TTS và preview của chuỗi không được xếp hàng, vì AI làm các bước này.
- **ai_auto**: chuỗi chỉ chạy download/proxy. Khi proxy xong, engine tạo AI run
  (`mode=ai_auto`). AI tự gọi OCR/ASR, tách nhạc, dịch, chọn giọng và thông số.

Nối chuỗi với run: bước nối chạy trong cùng transaction hoàn tất job cuối của phần chuỗi,
nên idempotent (mỗi chuỗi tối đa một run; đã có run đang hoạt động thì không tạo thêm).
Nếu không có AI connection hợp lệ, chuỗi vẫn hoàn tất bình thường, video sang
"Cần cấu hình AI" kèm nút mở Settings. Không có gì chạy dở.

### 5.3 Tool mới cho AI (đều chạy qua job queue và revision hiện có)

| Tool | Làm gì | Dựa trên |
|---|---|---|
| `run_extraction(mode, region?, languages?)` | Tạo extraction nháp OCR/ASR/hybrid làm active extraction; AI chờ job | job `extract` hiện có |
| `run_separation()` | Tách nhạc nền/giọng khi AI muốn giữ nhạc gốc | job `separate` |
| `list_voice_references()` | Liệt kê reference trong thư viện: thời lượng, transcript, tên preset, ghi chú | `preset_assets` |
| `select_voice_reference(asset_id)` | Gán reference cho video (copy thành artifact, cập nhật localization settings) | luồng Setup → Voice hiện có |
| `set_subtitle_layout(...)` | Vùng sub, vùng che sub gốc, kiểu chữ | mở rộng `update_render_spec` |

Ở **ai_auto**, AI tự dịch bằng `apply_segment_changes`. Không có job translate nào chạy.
Ở **ai_review**, AI không đổi giọng/provider; ở ai_auto, AI chỉ được chọn giọng trong thư viện.
Thư viện trống, hoặc không có reference hợp lệ (≤15 giây): run dừng `waiting_review`
với đúng một issue "Thêm giọng vào thư viện", kèm link.

### 5.4 Giới hạn reference (mọi chế độ, kể cả Manual)

Người dùng quyết định: áp dụng cho **mọi chế độ**. Đây là ngoại lệ có chủ đích với
điều "Manual không đổi hành vi", vì reference dài vốn đã gây lẫn giọng ở Manual.
Reference voice dài hơn **15 giây** bị từ chối khi tải lên/lưu (Presets và Setup → Voice),
với thông báo rõ ràng. Bước TTS cũng kiểm tra lại và lỗi ngay, không sinh audio.
Reference cũ đang dài hơn 15 giây được đánh dấu "cần thay" trong thư viện.
**Không tự cắt**, vì cắt audio phải đoán đúng chỗ ngắt của text.
Người dùng chọn mức 15 giây (thay vì 12). Lưu ý đã biết: reference 13,8 giây của video
`demo-rednote` vẫn gây lẫn giọng, nên mức này không chặn được trường hợp đó.

### 5.5 UI

**Settings → Workflow** (mục mới, đặt trên AI Connections):
```
Chế độ mặc định   [ Manual | AI review | AI auto ]   (segmented control)
AI connection     [ Gemini · gemini-2.5-pro ▾ ]       (bắt buộc với 2 chế độ AI)
Giới hạn mỗi run  Lượt [40]  Repair [5]
```

**Video Setup** (khối đầu trang, thay cho các thông số rời rạc):
```
Chế độ  ( ) Manual     Code chạy OCR → dịch → voice. Bạn tự duyệt.
        ( ) AI review  Code làm nháp, AI sửa và kiểm tra, dừng ở preview.
        (•) AI auto    AI làm từ đầu, dừng ở preview chờ bạn duyệt.
        · Theo mặc định (AI auto)  ← khi chưa ghi đè
Ghi chú cho AI  [ giọng nữ trẻ, giữ tên riêng tiếng Trung …        ]
                                                    [ Bắt đầu ]
```
- **AI auto**: chỉ có chế độ, ghi chú và nút. Có khối "Thông số AI đã chọn" chỉ đọc
  (chế độ trích, vùng sub/che, kiểu chữ, giọng, tách nhạc), hiện sau khi AI đã chọn, kèm
  nút "Chuyển sang tự chỉnh" (đổi video sang AI review, mở form).
- **Manual / AI review**: form chia theo bước, mỗi bước một nhóm thu gọn được:
  Trích sub → Dịch → Giọng → Hình ảnh & âm thanh. Bước nào AI sẽ làm thay ở
  AI review thì ghi rõ "AI sẽ kiểm tra/sửa".

**Video card**:
```
[thumbnail]                         ⋯
frameflow-rednote #6a11…
(AI auto)  (Chờ duyệt)               ← pill chế độ + pill trạng thái
● Tải về  ● Sub  ● Dịch  ◐ Voice  ○ Preview   ← dải bước chung
"AI đang tạo voice · 12/26"           ← dòng chi tiết từ AI run hoặc job
```
Pill chế độ có màu khác nhau, kèm tooltip mô tả. Dải bước lấy trạng thái từ job
(Manual) hoặc từ AI run cộng các job con (2 chế độ AI). Bấm khi "Chờ duyệt" sẽ mở
màn Review.

**Review (trang video)**: tab Editor hiện tại giữ nguyên. Thêm màn **Duyệt** cho 2 chế độ AI:
preview player, tóm tắt AI đã làm gì (số câu sửa, số câu dịch, giọng đã chọn, các
review pass/fail), danh sách issue còn mở, rồi hai nút **Render final** và
**Yêu cầu AI sửa tiếp** (có ô ghi chú; resume run cùng giới hạn mới). Tab AI Workflow
trong Editor trở thành chi tiết kỹ thuật của run (lượt, repair, hoạt động).

### 5.6 Vòng đời run, chỉnh tay và các lối bắt đầu khác (quyết định của Claude)

- **Hoàn tất ở chế độ AI**: với run có `mode` AI, cổng hoàn tất dùng
  `readiness(include_preview=True, include_final=False)`. Prompt bỏ `render_final`.
  Run sang `completed` khi preview đã qua review, nên không chặn lần Start sau.
  Video hiện "Chờ duyệt" (dẫn xuất từ run AI mới nhất `completed` mà chưa có final render
  ở revision hiện tại).
- **Render final** là job render thường từ trạng thái đã duyệt; AI không tham gia.
- **Yêu cầu AI sửa tiếp** mở một run mới cùng chế độ, goal gồm ghi chú của người dùng,
  issue còn mở và tóm tắt run trước. Mọi kết quả đã lưu được giữ.
- **Run đang hoạt động** (`queued|running|waiting_job`): Editor chỉ đọc, banner
  "AI đang chạy", nút "Tạm dừng AI để sửa" (hủy run an toàn tại ranh giới tool;
  kết quả đã lưu được giữ). Khi run đã dừng/hoàn tất, người dùng sửa tự do.
- **Câu người dùng đã sửa tay** (`user_edited_at` sau lần AI ghi gần nhất) bị khóa với
  run sau: `apply_segment_changes` từ chối sửa các câu này, trừ khi ghi chú cho AI
  cho phép rõ ràng.
- **Video đã có sub/dịch** khi Start ở chế độ AI: AI làm tiếp trên active extraction.
  `run_extraction` chỉ tự đặt bản mới làm active khi chưa có câu nào sửa tay. Nếu có,
  run dừng `waiting_review` và hỏi người dùng (dùng luồng duyệt extraction hiện có).
- **Start batch / "Start all ready"**: theo chế độ hiệu lực của từng video. Video AI auto
  được coi là "sẵn sàng" khi đã tải về, không cần setup.
- **Nút chạy lại từng bước trên card**: ẩn ở 2 chế độ AI, thay bằng "Yêu cầu AI sửa".
- **Công cụ theo chế độ**: AI review có mọi tool hiện có cộng `run_separation` và
  `set_subtitle_layout`; không có `run_extraction`, `select_voice_reference`.
  AI auto có đủ tool mới.
- **TTS ở AI auto**: luôn F5 với reference chọn từ thư viện, kể cả khi preset đặt Azure.
- **Nhiều run cùng lúc** (người dùng quyết định): các run AI được xếp hàng và chạy
  **lần lượt từng run**, như coordinator hiện tại. Không có giới hạn chi phí theo batch,
  chỉ giới hạn lượt và repair của mỗi run.
- Schema tạo run nâng `max_repairs` tối đa lên 10 (khớp resume) để dùng mặc định 5.

### 5.7 Trạng thái video

Thêm các trạng thái hiển thị (dẫn xuất, không thêm cột nếu suy được):
`AI đang chạy`, `Chờ duyệt`, `AI cần bạn` (run `waiting_review` vì lý do khác hoàn tất),
`Cần cấu hình AI`. Trạng thái Manual giữ nguyên.

## 6. Kiểm chứng

- Engine: chọn chế độ (mặc định/ghi đè), chuỗi theo từng chế độ, bước nối chuỗi → run
  (idempotent, thiếu connection), tool mới (extraction, chọn giọng, layout), giới hạn
  reference 12 giây, Manual không đổi (test chuỗi hiện có giữ nguyên).
- UI: Settings Workflow, Setup theo chế độ, pill trên card, dải bước dùng AI run, màn Duyệt.
- Chạy thật trên app: một video ở AI auto từ lúc vừa tải về đến "Chờ duyệt", với reference ≤15 giây.

## 7. Để lại cho người làm (các quyết định của Claude, chỉnh được)

- Tên hiển thị tiếng Việt/Anh của chế độ theo ngôn ngữ UI hiện tại của app.
- Giới hạn mặc định mỗi run: 40 lượt, 5 repair (từ quan sát run thật).
- AI review không chạy job TTS/preview của chuỗi; AI chịu trách nhiệm hai bước này.
- Video đang có run dở khi đổi chế độ: không tự hủy run; lần Start kế tiếp hỏi xác nhận.
- Màu pill: Manual trung tính, AI review xanh dương, AI auto tím (theo token màu hiện có).
