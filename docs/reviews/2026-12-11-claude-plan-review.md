# Review độc lập: FrameFlow Phase 1 (design + feasibility + full implementation plan)

> Cập nhật 2026-12-12: tài liệu dưới đây là review lịch sử của design/plan trước các milestone chi tiết. Trạng thái hiện tại của canonical và M1–M8 nằm trong [báo cáo sửa và review vòng 2](2026-12-12-plan-repair-round2.md). Các nhận xét cũ không tự động là finding còn mở.

Người review: Claude, đã được Codex soát chéo một vòng và sửa theo kết quả soát.
Phạm vi: `docs/frame-flow-phase-1-design.md`, `docs/phase-2-backlog.md`,
`docs/superpowers/plans/2026-12-11-phase-1-feasibility.md`,
`docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md`, cùng thread Codex dẫn tới các tài liệu này.
Chỉ review tài liệu, chưa chạy thử gì. Các nhận định về thư viện bên ngoài chưa được kiểm chứng trên phiên bản
mới nhất; chúng là ứng viên để benchmark, không phải kết luận.

## Kết luận ngắn

Các quyết định lớn đều đúng: desktop trước, VPS để phase 2, không dùng n8n, làm feasibility trước (plan đã có bước chạy thử
trọn một video 5 phút, chưa thực hiện), editor lưu project spec và chỉ render một lần, TTS theo từng segment, render từ snapshot bất
biến. Các rủi ro về độ dài câu TTS và đóng gói ML **đã được plan nhận diện**.

Những chỗ cần bổ sung hoặc chỉnh:

1. Preset đã được nhắc tới nhưng **chưa có schema/API/cách áp dụng**. Luồng batch tự chạy tới bước duyệt cũng
   chưa được đặc tả.
2. Thiếu: tách nhạc nền, quản lý cookie nguồn, cập nhật yt-dlp độc lập, cache dịch chưa tính ngữ cảnh, và chặn
   kết quả trả về muộn từ một attempt đã bị hủy.
3. Có thể **đơn giản hóa** một số cơ chế hạ tầng, nhưng phải giữ đúng các bảo đảm về tính đúng của dữ liệu (mục B).

## A. Thiếu hoặc chưa đặc tả đủ

### A1. Preset chưa có hợp đồng dữ liệu (quan trọng nhất)
Preset được nhắc tới ở design:51 ("render presets"), feasibility:156 và backlog phase 2:44 ("template
application"). Nhưng `Batch` (full-plan:102) không trỏ tới preset nào, và Task 2 (full-plan:395) không có
repository cho Preset. Luồng "dán 10 link → chọn preset → tự chạy tới bước duyệt → chỉ mở editor cho video có
cảnh báo" cũng chưa được đặc tả.
- Đề xuất: entity `Preset` chứa giá trị mặc định cho extraction, render spec, giọng đọc và hồ sơ dịch.
  `Batch.preset_id` trỏ tới preset; khi import thì copy giá trị vào ExtractionConfig và RenderSpec. Định nghĩa rõ
  chuỗi bước tự động từ download tới `waiting_review`, có thể bằng một kiểu job riêng hoặc bằng quy tắc nối job.
- Phase 2 dùng lại đúng pipeline này trên VPS.

### A2. Tách nhạc nền chưa được lên kế hoạch
Design:110 và full-plan:189 có nhắc "music mode", nhưng Task 7 (full-plan:467) chỉ trộn audio gốc với giọng mới.
Không có bước tách, không có backend, không có artifact dạng stem.
- Thêm bước tách tùy chọn. Ứng viên benchmark là Demucs (htdemucs) hoặc audio-separator. Đo trên M1 và RTX 2060
  với video thật. Kết quả tách **không bảo đảm sạch hoàn toàn**: có thể lọt tiếng nói hoặc mất hiệu ứng âm thanh,
  nên cần nghe thử để đánh giá.
- Nếu nguồn đã có sẵn track nhạc riêng thì dùng luôn, bỏ qua bước tách.

### A3. Quản lý cookie và phiên đăng nhập nguồn
Design:80 có thừa nhận việc dùng phiên đăng nhập do người dùng cung cấp, và full-plan:423 có test trường hợp
cần đăng nhập. Nhưng chưa có thiết kế cho việc import, lưu, báo hết hạn và thay cookie theo từng platform.
Keyring cho API key không thay thế được phần này.
- Lưu ý: có cookie không có nghĩa là extractor sẽ chạy. Lỗi "cần cookie mới" phải được chẩn đoán như một lỗi truy
  cập nguồn, không tự động hiểu là "phiên đăng nhập đã hết hạn".

### A4. Cập nhật yt-dlp độc lập với app
Full-plan:27 và :419 chọn yt-dlp nhưng không có cơ chế cập nhật. Nếu yt-dlp bị đóng cứng trong executable
PyInstaller thì mỗi lần extractor hỏng lại phải phát hành bản app mới.
- Nên quản lý yt-dlp tách khỏi bundle, có hiển thị phiên bản, nguồn cập nhật được kiểm soát, thay thế nguyên tử
  (atomic) và có rollback.

### A5. Cache dịch chưa tính ngữ cảnh (lỗi đúng/sai)
Full-plan:447 gửi kèm câu lân cận làm ngữ cảnh, nhưng khóa cache ở :449 chỉ gồm hash segment, provider/model,
ngôn ngữ và prompt revision. Khi sửa câu bên cạnh, cache vẫn trả về bản dịch cũ dù đại từ hoặc thuật ngữ có thể
đã phải đổi.
- Hash toàn bộ request thực tế (gồm ngữ cảnh và glossary), và định nghĩa quy tắc invalidate các câu lân cận.

### A6. Chặn kết quả muộn theo attempt (lỗi đúng/sai)
Full-plan:361 chỉ loại kết quả khi input revision/hash đổi. Tình huống lỗi: hủy job rồi retry với cùng input **và
cùng revision**, attempt cũ vẫn có thể trả về muộn và qua được kiểm tra revision/hash.
- Chỉ promote kết quả khi đó là attempt đang active và job ở trạng thái cho phép. Kết quả từ attempt cũ chỉ được
  giữ làm cache. Thêm test cho tình huống này.

### A7. Tràn thời lượng TTS: rủi ro đã có, cần thêm chiến lược
Rủi ro này đã nằm trong design:153 và feasibility:44. Quy tắc hiện tại là tăng tốc tối đa 1.2×, vượt thì chặn
render (full-plan:359). Vượt nhiều hay ít là điều Task 0 sẽ đo, chưa phải sự thật. Các chiến lược nên đưa vào
thử nghiệm:
- Prompt dịch có ngân sách độ dài. Đây chỉ là heuristic, không bảo đảm khớp thời lượng.
- Tự dịch lại ngắn hơn một lần, kiểm tra để không mất nghĩa.
- Mượn khoảng lặng phía trước câu kế tiếp, không đè lên lời thoại, và khoảng mượn phải đi vào cache key của bước
  fitting.
- Trần tốc độ để cấu hình được.

## B. Chỗ có thể đơn giản hóa, kèm điều kiện phải giữ

| Cơ chế | Có thể đơn giản thành | Bắt buộc giữ |
|---|---|---|
| ProviderRequest ledger 3 capability và quy trình reconcile | Một cờ `outcome_unknown` được lưu bền, kèm trần chi phí | Khi crash sau lúc đã gửi request, **không tự động gửi lại**; người dùng phải xác nhận retry vì có thể bị tính phí thêm (full-plan:288). Cache chỉ có tác dụng sau khi response đã được lưu |
| JobEvent lưu 7 ngày, replay theo high-water | Event chỉ dùng để thông báo; state trong DB là nguồn sự thật | Khi kết nối lại: subscribe trước rồi GET state, **và** chặn việc ghi đè theo thứ tự: buffer event trong lúc đồng bộ ban đầu, hoặc mỗi response có revision tăng dần và UI bỏ qua response cũ hơn. Poll định kỳ chỉ là lớp bổ sung, không thay được một trong hai cơ chế này. Chỉ dựa vào thứ tự subscribe thì một GET cũ vẫn có thể ghi đè trạng thái mới hơn (xem cơ chế buffer ở full-plan:352) |
| Revision cho từng segment, segment-set và EditorDraft commands | Một revision cho mỗi source | Save phải compare-and-swap nguyên tử. Khi xung đột phải giữ lại draft. Kiểm tra input hash trước khi promote kết quả job. Output của job tách khỏi hàng của editor |
| Media ticket kèm Range/HEAD tự cài | Asset protocol của Tauri v2, vốn đã xử lý byte-range. Cần kiểm chứng phiên bản WebView, phạm vi asset, seek và đồng bộ âm thanh | Nếu Python phục vụ media thì dùng **token riêng chỉ cho media**, không dùng token API có quyền ghi. Vẫn kiểm tra path và quyền sở hữu |
| Mỗi project một DB, hàng đợi FIFO dùng chung | Một DB cho toàn app, **hoặc** giữ DB riêng nhưng định nghĩa một scheduler chung | Phải chốt rõ một trong hai; hiện plan chưa nói ai phục vụ hàng đợi |
| Ngưỡng chất lượng có nhãn (feasibility:40–41) | Giảm số cue gán nhãn | Giữ phép đo **recall và lệch thời gian**, vì nghe thử không phát hiện được câu bị sót hoặc lệch timestamp |

## C. Ứng viên benchmark trong Task 0 (chưa phải kết luận)

- **OCR:** RapidOCR (model Paddle chạy trên ONNX Runtime). Có thể né được runtime Paddle, nhưng việc "dễ đóng gói
  hơn" phải đo trên cả hai máy. Plan đã cảnh báo ONNX không phải bản thay thế tự động (feasibility:142).
- **ASR tiếng Trung:** SenseVoice và Paraformer (hai model khác nhau, chạy qua tooling FunASR) so với
  faster-whisper. Bắt buộc phải ra **timestamp theo từng câu dùng được**. MLX đã có trong plan (feasibility:115).
- **TTS tiếng Việt:** cần chốt sớm vì quyết định chất lượng. Ứng viên: Azure, Google, FPT.AI, Viettel AI,
  ElevenLabs.
- **Preview phụ đề:** JASSUB (libass chạy bằng WASM) giúp preview phụ đề sát hơn canvas, nhưng không bảo đảm khớp
  hoàn toàn và không kiểm tra được blur, crop, watermark hay audio. Vẫn **giữ bước preview render bằng FFmpeg**
  (full-plan:350).
- **Đóng gói:** `python-build-standalone` cùng `uv` là một phương án để thử trong Task 5. Nó không tự giải quyết
  wheel tương thích, driver CUDA, kích thước model hay license. Nếu cài thêm lúc chạy lần đầu thì cần mạng, phải
  pin hash và test trên máy sạch.

## D. Thứ tự thực hiện

Task 0 đã **lên kế hoạch** chạy thử trọn một video (feasibility:129, chưa thực hiện), Task 7 có render production, Task 13 là nghiệm thu. Gợi ý
bổ sung: sau Tasks 1–8, dựng một **vertical slice headless** (CLI chạy theo preset từ link tới MP4) trước khi
làm UI ở Tasks 9–11. Như vậy pipeline dùng được sớm và phase 2 tái sử dụng được.

## E. Việc nhỏ

- Chạy `git init`, vì plan ghi "commit theo task" nhưng thư mục chưa phải repo.
- Chuyển `2026-12-11-phase-1-implementation.md` (đã superseded) vào `archive/` để agent không đọc nhầm.
- Thêm ước lượng khối lượng cho từng task để chia thành từng phiên làm việc của agent.
