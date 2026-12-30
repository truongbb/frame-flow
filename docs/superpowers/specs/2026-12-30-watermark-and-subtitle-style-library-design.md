# Thư viện watermark và kiểu phụ đề

Ngày: 30/12/2026. Trạng thái: thiết kế chờ duyệt (đã qua builder check, một vòng review độc lập và một vòng Codex; mục 7.6 và 7.7 là các chỉnh sửa sau review, ghi đè phần trên khi mâu thuẫn). Người dùng đã chọn: thư viện có preset trỏ tới (6.A); thêm "chọn vị trí nhanh"; kiểu phụ đề không có vị trí riêng (7.3).

## 1. Ý định và lý do

Người dùng muốn thiết lập watermark và kiểu phụ đề **một lần** rồi dùng lại cho nhiều video và nhiều preset.

Hôm nay:

- **Watermark** (`domain/render.py` `Watermark`) chỉ là các mục nằm sẵn trong `RenderSpecValue.watermarks` của từng video hoặc từng preset. Không có tên, không dùng chung, không có trang quản lý.
- **Vị trí watermark** chỉ chỉnh được bằng cách vẽ hoặc gõ khung (`rect` chuẩn hoá), chưa có lựa chọn nhanh.
- **Trang sửa preset** (`PresetEditor.tsx` ~360-387) không chỉnh được font, cỡ, màu, viền của watermark, và chỉ có ô tải font cho phụ đề. Các trường này chỉ chỉnh được trong màn chỉnh video.
- **Lưu preset từ màn chỉnh video** (`presetFromDraft`, `applyPreset` trong `features/sources/video-setup-model.ts`) bỏ watermark ảnh và font riêng, vì tệp của dự án không phải tệp của thư viện preset.
- **Kiểu phụ đề** (`SubtitleStyle`) nằm lẫn trong preset, không đặt tên được, không chọn riêng được. Áp preset ghi đè cả các trường người dùng đã tự chỉnh (bỏ qua `user_style_fields`).
- **Kho giọng mẫu** (`voices`, migration 0019, `services/voices.py`, `api/routes/voices.py`, `features/voices/`) là mô hình sẵn có để làm theo: một trang riêng trên thanh điều hướng, preset trỏ tới một mục bằng id, và khi tạo lô thì `prepare_preset_freeze` chép tệp vào dự án.

## 2. Mục tiêu

- Trang **"Watermark"** trên thanh điều hướng:
  - liệt kê, tạo, đổi tên, sửa, nhân bản, xoá watermark;
  - mỗi watermark là chữ hoặc ảnh, có font, cỡ chữ, màu, viền, độ mờ;
  - có **vị trí nhanh** (mục 5) và xem trước trên khung mẫu dọc 9:16 và ngang 16:9.
- Trang **"Kiểu phụ đề"** trên thanh điều hướng:
  - liệt kê, tạo, đổi tên, sửa, nhân bản, xoá kiểu phụ đề;
  - mỗi kiểu có font, cỡ, độ đậm, màu chữ, viền, bóng, nền (màu, chuyển màu, bo góc);
  - có xem trước một dòng mẫu.
  - Kiểu phụ đề **không** có vị trí riêng: phụ đề Việt vẫn đè đúng chỗ chữ Trung bị che, như hôm nay (người dùng chọn, xem 7.3).
- **Preset trỏ tới thư viện:** chọn nhiều watermark và tối đa một kiểu phụ đề.
  - Sửa một mục trong thư viện thì mọi preset đang trỏ tới đều đổi theo.
  - Lô đã tạo giữ bản đóng băng như hôm nay. Video đang làm không bị đổi ngang.
- **Màn chỉnh video:**
  - "Thêm watermark từ thư viện";
  - "Áp dụng kiểu phụ đề" từ thư viện;
  - "Lưu watermark này vào thư viện" và "Lưu kiểu chữ này vào thư viện".
  - Watermark ảnh và font riêng không còn bị mất khi đi qua thư viện.
- **Không xoá được** một mục đang có preset dùng. Thông báo kèm tên các preset đó.

## 3. Ngoài phạm vi (non-goals)

- Không đổi cách render watermark và phụ đề. Bản đóng băng vẫn là các `Watermark` / `SubtitleStyle` bình thường, trỏ tới tệp của dự án, nên `media/render/plan.py` và `execute.py` không cần sửa.
- Không làm hiệu ứng động cho watermark (chạy, nhấp nháy, xuất hiện theo thời điểm).
- Không đồng bộ ngược: sửa watermark trong một video không sửa mục thư viện, trừ khi người dùng bấm "Lưu vào thư viện".
- Vùng OCR và vùng che phụ đề gốc không thuộc kiểu phụ đề. Chúng phụ thuộc từng video gốc.

## 4. Anti-goals (làm vậy là hỏng dù chạy được)

- Sửa thư viện mà làm đổi video hoặc lô **đã tạo**.
- Xoá một mục thư viện làm hỏng preset hoặc lô đang dùng.
- Áp kiểu phụ đề mà ghi đè các trường người dùng đã tự chỉnh mà không báo.
- Mất dữ liệu preset hiện có khi nâng cấp. Watermark và kiểu chữ đang nằm trong preset phải giữ nguyên.

## 5. Vị trí nhanh

- **9 điểm neo:** trên trái, trên giữa, trên phải, giữa trái, chính giữa, giữa phải, dưới trái, dưới giữa, dưới phải. Giao diện là lưới 3×3 bấm chọn.
- **Lề:** khoảng cách tới mép theo % chiều ngang và % chiều dọc của khung. Mặc định 3%, chỉnh bằng thanh trượt.
- **Kích thước:**
  - watermark ảnh: chiều rộng theo % khung hình, giữ tỉ lệ ảnh;
  - watermark chữ: khung tính theo cỡ chữ.
- **Từ neo ra khung (đã quyết, builder check 1):**
  - Lúc tạo lô, video chưa tải nên chưa biết khung dọc hay ngang. Vì vậy vị trí **không** được tính ra `rect` lúc đóng băng.
  - `Watermark` (domain/render.py) thêm trường tuỳ chọn `placement` = `{anchor, margin_x_pct, margin_y_pct, width_pct}`. Thiếu trường này (dữ liệu cũ, hoặc người dùng đã kéo tay) thì dùng `rect` như hôm nay.
  - `rect` được tính từ `placement` ở **lúc render** (`media/render/plan.py`, nơi đã biết kích thước khung đầu ra) và ở **màn xem trước** (UI), theo cùng một công thức. Cùng một watermark nằm đúng góc trên cả video dọc lẫn ngang.
  - Watermark chữ: kích thước khung tính theo `font_size_px` (pixel khung đầu ra) và độ dài chữ đo được. Watermark ảnh: theo `width_pct` và tỉ lệ ảnh.
  - Người dùng vẫn kéo tay được. Khi kéo tay, watermark bỏ `placement` và lưu `rect` ("tự do").
  - Điều này nới non-goal ở mục 3: phần render có một thay đổi nhỏ, là tính `rect` từ `placement`.

## 6. Các cách đã cân nhắc (Approaches)

- **A. Thư viện, preset trỏ tới (đã chọn).**
  - Watermark và kiểu phụ đề là bản ghi riêng có id. Preset lưu danh sách id. Khi tạo lô thì đóng băng thành bản sao, giống kho giọng mẫu.
  - Ưu: sửa một chỗ thì mọi preset đổi theo; dùng lại nguyên mô hình giọng mẫu.
  - Nhược: cần migration và bảo vệ khi xoá.
- **B. Thư viện chỉ là kho mẫu, chọn vào thì chép ra (không chọn).**
  - Ít việc hơn.
  - Đổi logo kênh thì phải sửa lại từng preset, đúng cái người dùng muốn tránh.
- **C. Giữ nguyên preset, chỉ thêm UI chỉnh đủ trường trong trang preset (không chọn).**
  - Không giải quyết việc dùng chung giữa nhiều preset và nhiều video.

## 7. Thiết kế đã quyết

### 7.1 Dữ liệu (engine)

Migration mới, số kế tiếp sau 0023. Theo ghi nhớ của dự án, phải sao lưu DB trước khi chạy.

- Bảng **`watermark_library`**:
  - `id`, `name` (duy nhất), `kind` (text|image), `text`;
  - tệp ảnh: `image_rel_path`, `image_sha256`, `image_size`;
  - tệp font: `font_rel_path`, `font_sha256`, `font_size`;
  - `font_size_px`, `font_color`, `outline_color`, `outline_px`, `opacity`;
  - vị trí: `placement_json` = `{mode: "anchor"|"free", anchor, margin_x_pct, margin_y_pct, width_pct}` hoặc `{mode:"free", rect}`;
  - `revision`, `created_at`, `updated_at`.
- Bảng **`subtitle_style_library`**:
  - `id`, `name` (duy nhất);
  - `style_json`: một `SubtitleStyle` nhưng không có `font_artifact_id`;
  - tệp font: `font_rel_path`, `font_sha256`, `font_size`;
  - `revision`, `created_at`, `updated_at`.
  - Không có vị trí (7.3).
- **Nơi lưu tệp:** tệp ảnh và font của thư viện nằm trong `<app-data>/library/watermarks/` và `<app-data>/library/styles/`, giống cách kho giọng mẫu cất tệp. Mở `services/voices.py` để theo đúng kiểu đường dẫn và kiểm tra.
- **Preset:** `PresetValue` thêm `watermark_ids: list[UUID]` và `subtitle_style_id: UUID | None`. Bản ghi preset cũ không có hai trường này thì mặc định rỗng hoặc null.
- **Watermark nằm sẵn trong preset** (`render_spec_defaults.watermarks`) vẫn được giữ và vẫn chạy như cũ. Không tự chuyển sang thư viện.
  - Khi một preset có cả watermark nằm sẵn lẫn `watermark_ids`, đóng băng dùng cả hai: nằm sẵn trước, thư viện sau.
- **API** (theo mẫu `api/routes/voices.py`):
  - `GET/POST /watermark-library`, `GET/PUT/DELETE /watermark-library/{id}`, `GET /watermark-library/{id}/content` (ảnh và font);
  - tương tự cho `/subtitle-style-library`;
  - `DELETE` trả lỗi mới `LIBRARY_ITEM_IN_USE` (409) kèm danh sách tên preset đang dùng.
- **Đóng băng** (`services/presets.py` `prepare_preset_freeze` / `commit_preset_freeze`):
  - đọc các mục thư viện mà preset trỏ tới;
  - chép tệp ảnh và font vào dự án thành `Artifact` (`producer_step="preset_freeze"`);
  - giữ `placement` trong `Watermark` đóng băng (không tính `rect` lúc này);
  - sinh `Watermark` / `SubtitleStyle` bình thường vào bản đóng băng.
  - `commit_preset_freeze` kiểm tra revision của từng mục thư viện như đang làm với giọng (`RevisionConflict` khi đổi giữa chừng).
- **Áp vào một video đang chỉnh:**
  - API mới `POST /sources/{id}/library/watermarks` (`{library_id}`) chép tệp vào dự án và trả về `Watermark` để UI thêm vào bản nháp;
  - `POST /sources/{id}/library/subtitle-style` (`{library_id}`, `overwrite_all: bool`) chép font và **áp ngay trên engine**:
    - các trường do kiểu đặt không bị tính là người dùng tự chỉnh (xoá chúng khỏi `user_style_fields`);
    - mặc định giữ các trường người dùng đã tự chỉnh;
    - `overwrite_all=true` áp mọi trường và đặt `user_style_fields` về rỗng;
    - trả về spec mới cùng số trường đã giữ, để UI báo "Đã giữ N chỉnh sửa của bạn".
  - Việc chép tệp chạy trên engine, nên watermark ảnh và font không còn bị mất.
- **Lưu từ video vào thư viện:** `POST /watermark-library/from-source` và `/subtitle-style-library/from-source` nhận **giá trị trong bản nháp** (`{source_id, watermark: Watermark, name}` hoặc `{source_id, style: SubtitleStyle, name}`), như ở 7.6. Engine kiểm tra artifact rồi chép tệp vào thư viện.

### 7.2 Giao diện

- **Thanh điều hướng** (`app/AppShell.tsx` `NAV`): thêm "Watermark" và "Kiểu phụ đề", cạnh "Giọng mẫu". Có route, `paths`, tiêu đề, và chuỗi en/vi.
- **Trang Watermark:**
  - danh sách thẻ có xem trước nhỏ;
  - trình sửa gồm loại, chữ hoặc ảnh, font, cỡ, màu, viền, độ mờ, lưới 3×3 vị trí nhanh, lề, kích thước;
  - xem trước trên khung mẫu dọc và ngang. Dùng lại `WatermarkContent` cho phần xem trước.
- **Trang Kiểu phụ đề:**
  - tách phần chỉnh kiểu trong `TextStylePanel.tsx` thành component dùng chung `SubtitleStyleFields`, dùng ở cả trang này lẫn màn chỉnh video;
  - xem trước một dòng mẫu trên khung dọc và ngang.
- **Trang sửa preset:**
  - mục watermark thành bộ chọn nhiều mục từ thư viện, kèm nút "Mở thư viện". Watermark cũ nằm sẵn trong preset vẫn hiện, đánh dấu "riêng của preset", sửa hoặc xoá được;
  - mục kiểu phụ đề thành bộ chọn một mục, hoặc "Không dùng".
- **Màn chỉnh video:**
  - ở mục Watermark của `RegionsPanel` có nút "Từ thư viện" và "Lưu vào thư viện" cho watermark đang chọn;
  - ở bảng kiểu chữ có "Áp dụng kiểu từ thư viện" và "Lưu kiểu này vào thư viện".
  - **Áp kiểu:** giữ các trường người dùng đã tự chỉnh (`user_style_fields`) và hiện thông báo "Đã giữ N chỉnh sửa của bạn". Kèm nút "Ghi đè tất cả".

### 7.3 Kiểu phụ đề không có vị trí (người dùng chọn A)

- `subtitle_box` hôm nay làm ba việc cùng lúc: vùng OCR, vùng che chữ Trung, và chỗ đặt phụ đề Việt (`normalize_subtitle_box_masks`, `linkSubtitleMask`, `presetFromDraft` dùng nó làm vùng OCR). Một "vị trí" trong kiểu phụ đề mà dời khung này thì sẽ dời luôn vùng OCR và vùng che.
- Vì vậy kiểu phụ đề chỉ gồm font và các trường trình bày. Áp kiểu không bao giờ đổi `subtitle_box`.

### 7.4 Áp preset và lưu thành preset trong màn chỉnh video (builder check 4)

- **Áp preset có `watermark_ids` / `subtitle_style_id`:**
  - UI gọi engine để chép các mục thư viện vào dự án, qua các API ở 7.1, rồi mới gộp vào bản nháp.
  - Watermark của preset **thay** watermark của video, như hôm nay.
  - Kiểu phụ đề của preset áp theo quy tắc ở 7.1.
  - "Áp preset" giữ nguyên cách xử lý `user_style_fields` như hôm nay. Chỉ "áp kiểu từ thư viện" theo quy tắc mới.
- **"Lưu thành preset" (`presetFromDraft`):**
  - watermark ảnh và watermark có font riêng được **tự động lưu vào thư viện**, với tên "<tên preset> – watermark N", và preset trỏ tới bằng id;
  - font phụ đề riêng thì tạo một kiểu phụ đề "<tên preset> – kiểu chữ" trong thư viện, và preset trỏ tới nó;
  - nhờ vậy không còn mất tệp.

### 7.5 Ngoài đợt này (builder check 5)

- Nhãn trạng thái preset ("đã cũ", "đã sửa") trong màn chỉnh video **chưa** tính đến việc sửa mục thư viện. Để làm sau.

### 7.6 Chi tiết sau review (ghi đè các chỗ mâu thuẫn ở trên)

**Áp kiểu và quyền sở hữu trường** (thay cho "áp ngay trên engine" ở 7.1):
- API áp kiểu là **thuần**: chép font vào dự án và trả về `{style, applied_fields}`, **không ghi** spec. UI gộp vào bản nháp, giống cách giọng của preset chờ tới khi bấm Lưu.
- `SetupPut` thêm `library_style_fields: list[str]`. `carry_user_ownership` bỏ các tên này khỏi danh sách trường người dùng sở hữu, và không tính chúng là "đã đổi".
- "Áp preset" dùng cùng cơ chế: các trường do preset đặt không bị tính là người dùng sở hữu, sửa lỗi đếm thừa hiện nay. Áp preset vẫn ghi đè mọi trường như hôm nay, kể cả kiểu thư viện của preset. Chỉ "Áp kiểu từ thư viện" mới mặc định giữ các trường người dùng đã sửa. "Ghi đè tất cả" thì đặt `user_style_fields` về rỗng.

**Kiểu thư viện chứa gì:**
- `style_json` **không** chứa `alignment`, `margin_left_px`, `margin_right_px`, `margin_vertical_px`. Các trường này thuộc vị trí nên ở lại preset hoặc video.
- Khi preset có `subtitle_style_id`, kiểu thư viện thay các trường trình bày của `subtitle_style` nằm sẵn trong preset; các trường vị trí giữ nguyên.
- Trang preset hiện kiểu thư viện đang chọn. Phần nằm sẵn trong preset chỉ hiện các trường vị trí.
- `SubtitleRegion.style` (vùng phụ) không bị đụng tới.
- **Kích thước là tuyệt đối** (pixel khung đầu ra), như hôm nay: `font_size_px`, lề, bo góc của kiểu và `font_size_px` của watermark chữ. Cùng một kiểu sẽ trông nhỏ hơn trên video 1080p so với 720p. Đây là quyết định của tôi, có thể đổi sau.

**`placement` và `rect` của watermark:**
- `rect` vẫn bắt buộc, đóng vai giá trị đã tính gần nhất. Khi có `placement` thì `placement` thắng.
- Mỗi bên có một hàm phân giải duy nhất: `resolve_watermark_rect(w, out_w, out_h, measure)` ở engine, `resolveWatermarkRect(...)` ở UI. Mọi chỗ đang đọc `w.rect` đều dùng hàm này: `plan.py`, `OverlayLayer`, `WatermarkContent`, `boxesFromSpec`/`applyBoxes`, `OverlayFields`, `StageRegionEditor`, `PresetEditor`, `preset-form`.
- Chỉ bỏ `placement` khi người dùng kéo, đổi cỡ hoặc gõ số làm `rect` khác với giá trị đã phân giải.
- `completeRenderSpec` và `sameDraft` phải mang theo `placement` để trạng thái "chưa lưu" không nhấp nháy.

**Công thức vị trí** (engine và UI phải khớp, có bộ test chung với rect mong đợi):
- Neo tính theo khung đầu ra, gồm cả phần đệm (`content_x/y` trong `geometry.py`).
- Lề là `margin_x_pct` × chiều ngang và `margin_y_pct` × chiều dọc. Rect bị kẹp vào trong khung.
- **Ảnh:** chiều rộng = `width_pct` × chiều ngang, chiều cao giữ tỉ lệ ảnh. Engine đọc kích thước ảnh bằng PIL ở bước chuẩn bị và truyền vào đầu vào của plan, để plan vẫn thuần. UI lấy `naturalWidth`/`naturalHeight`. Render phải đổi để **giữ tỉ lệ** ảnh, và preview đổi `object-fill` thành giữ tỉ lệ.
- **Chữ:** cần `font_size_px` khi có `placement`. Chiều rộng = độ dài chữ ở cỡ đó + 2×viền + một khoảng đệm nhỏ; chiều cao theo ascent + descent. Engine đo bằng `text_layout.font_measure`, UI đo bằng canvas với cùng tệp TTF. `width_pct` chỉ áp cho ảnh.
- Xem trước ở trang thư viện dùng khung có kích thước cố định: 1080×1920 (dọc) và 1920×1080 (ngang).

**"Lưu thành preset" và "lưu vào thư viện":**
- Một endpoint duy nhất `POST /presets/from-source`, chạy trong một transaction: tạo các mục thư viện cần thiết và tạo preset.
  - Dùng lại mục đã có khi trùng nội dung: sha256 của ảnh hoặc font và các trường đều trùng.
  - Trùng tên thì thêm " (2)", " (3)".
  - Ghi `created_by_preset_id` để sau này đề xuất dọn các mục không còn dùng.
- `from-source` nhận **giá trị trong bản nháp** (`Watermark` / `SubtitleStyle`) kèm `source_id`. Engine kiểm tra mỗi artifact id là artifact sẵn sàng của dự án, như `validate_render_spec_assets` làm.
- Áp preset có watermark ảnh nằm sẵn hoặc font riêng: cũng chép qua endpoint này, để không mất như `applyPreset` hôm nay.

**Đóng băng và các trường hợp chạy đua:**
- Bản preset đã đóng băng không giữ id thư viện: sau khi mở rộng thì đặt `watermark_ids=[]` và `subtitle_style_id=None`, như với giọng.
- Mỗi `Watermark` lấy từ thư viện nhận `id` mới, và `watermark_ids` không được trùng. "Thêm từ thư viện" hai lần cũng ra hai id khác nhau.
- Mục thư viện bị xoá, hoặc đổi revision, giữa lúc chuẩn bị và lúc commit thì báo `RevisionConflict`. Wrapper làm theo `_copy_voice`.
- Sửa mục thư viện luôn ghi tệp mới dưới tên mới, rồi mới xoá tệp cũ sau khi commit. `PUT` cần `expected_revision`.

**Lưu trữ:**
- Preset lưu mỗi trường một cột, nên migration thêm `watermark_ids_json TEXT NOT NULL DEFAULT '[]'` và `subtitle_style_id TEXT` vào bảng `presets`.
- Dùng kiểu `UUIDStr`.
- Tạo và sửa preset phải kiểm tra các id mới qua `validate_preset_value` (chuyển từ `_validate_asset_refs` trong route sang `services/preset_validation.py`).
- Kiểm tra "đang được dùng" khi DELETE phải chạy trong cùng write transaction với lệnh xoá. Mã lỗi mới là `LIBRARY_ITEM_IN_USE`.
- Đây là hành vi **mới**, khác kho giọng mẫu: kho giọng cho xoá rồi gỡ giọng khỏi preset, còn thư viện này chặn xoá.
- Thư mục `library/watermarks` và `library/styles` cần hàm kiểm tra đường dẫn riêng, tương tự `safe_voice_file`.

**Xem trước:**
- `WatermarkContent` nhận nguồn ảnh hoặc font dạng URL: artifact của dự án, hoặc `/watermark-library/{id}/content`.
- Trang preset và trang thư viện dùng nguồn từ thư viện.

**Nhãn trạng thái preset:**
- So với kiểu **đã phân giải**: kiểu thư viện thắng kiểu nằm sẵn. Nếu không, video tạo từ preset có kiểu thư viện sẽ luôn hiện "khác preset".
- Phát hiện việc sửa thư viện sau đó vẫn để làm sau (7.5).

**Còn chấp nhận:**
- Chép tệp vào dự án trước khi bấm Lưu có thể để lại artifact mồ côi nếu người dùng bỏ bản nháp. Bước dọn dẹp định kỳ sẽ xử lý.
- Thêm `placement` làm đổi hash của snapshot mới. Snapshot cũ vẫn đúng vì được kiểm tra trên byte gốc.

### 7.7 Chỉnh sửa sau review của Codex

**Thứ tự watermark trong preset:**
- Preset không lưu "nằm sẵn trước, thư viện sau" (bỏ quy tắc ở 7.1). Thay vào đó preset lưu **một danh sách watermark có thứ tự**: `watermark_slots: list[{slot_id, source: "inline"|"library", inline: Watermark | None, library_id: UUIDStr | None, enabled: bool}]`.
- Render ghép watermark theo đúng thứ tự này, và bỏ qua slot `enabled=false`, giống hôm nay.
- Một mục thư viện được xuất hiện ở nhiều slot. Khi chống trùng, chỉ dùng lại *mục thư viện* trùng nội dung; mỗi slot vẫn giữ `slot_id` riêng.
- Khi đóng băng, mỗi slot thành một `Watermark` với `id` mới, theo thứ tự.
- Migration: `watermark_ids_json` ở 7.6 được thay bằng `watermark_slots_json`. Preset cũ không có cột này thì đọc từ `render_spec_defaults.watermarks`, mỗi watermark thành một slot `inline`. Dữ liệu cũ không mất, thứ tự giữ nguyên.

**Áp preset trong màn chỉnh video:**
- `POST /presets/from-source` biến **mọi** watermark trong bản nháp thành slot theo đúng thứ tự: ảnh và watermark có font riêng thành slot thư viện, watermark chữ thường thành slot `inline`. Sau đó xoá `render_spec_defaults.watermarks`. Phản hồi trả kèm `created_library_items: [{kind, id, name}]`.
- Có một thao tác riêng `POST /sources/{id}/materialize-preset` (`{preset_id}`). Nó đọc cả `preset_assets` cũ lẫn mục thư viện, chép vào dự án trong một transaction, rồi trả về các `Watermark` và `SubtitleStyle` đã đổi id sang artifact của dự án.
- `from-source` chỉ dùng cho chiều ngược lại: từ bản nháp của video ra thư viện hoặc preset.
- `applyPreset` ở UI dùng kết quả này thay cho việc lọc bỏ watermark ảnh và font như hôm nay.

**Quyền sở hữu trường trong màn chỉnh video:**
- `library_style_fields` (7.6) phải đi qua **cả hai đường lưu**: `SetupPut` và `EditorSaveRequest` (`api/schemas/editor.py`), cùng cách tuần tự hoá bản nháp của editor. Cả hai đường đều gọi `carry_user_ownership` với danh sách này.
- Trong bản nháp chưa lưu, UI giữ một tập "trường do kiểu thư viện vừa đặt" ở cả lịch sử setup và lịch sử editor.
  - Người dùng sửa trường nào thì bỏ trường đó khỏi tập.
  - Thay đổi chỉ về quyền sở hữu cũng tính là "chưa lưu".
  - Undo/redo khôi phục cả tập này.

**Đo chữ của watermark:**
- Không dùng `text_layout.font_measure`, vì hàm đó đo theo ô chữ của libass cho phụ đề.
- Watermark vẽ bằng FFmpeg `drawtext` với `fontsize` thô, nên cần một hàm đo riêng cho watermark, khớp với `drawtext`: độ rộng advance và ascent/descent của font ở đúng `fontsize` đó, đo bằng PIL `ImageFont.truetype(font, size).getbbox/getlength`.
- Trình duyệt đo bằng canvas với cùng tệp font, cùng cỡ chữ.
- Có bộ test chung với rect mong đợi cho vài chuỗi và font mẫu, ở cả engine lẫn UI.

**Lỗi khi chạy đua lúc đóng băng:**
- Khi chép, mở hoặc tính hash tệp thư viện bị lỗi, đọc lại dòng thư viện.
  - Dòng đã mất, hoặc revision đã đổi: báo `RevisionConflict`.
  - Revision không đổi: giữ lỗi tệp gốc.

**Dọn bản sao mồ côi:**
- `producer_step="library_materialize"` chỉ dùng cho hai thao tác trong màn chỉnh video: áp preset (`materialize-preset`) và "thêm từ thư viện" (`/sources/{id}/library/watermarks`, kể cả font của "áp kiểu").
- Bản sao lúc tạo lô (đóng băng) vẫn mang `producer_step="preset_freeze"` và **không bao giờ** bị dọn.
- Bước dọn dẹp (`jobs/cleanup.py`) xem artifact `library_materialize` là được phép dọn khi:
  - không còn spec nào của dự án tham chiếu (kể cả snapshot đã ghim);
  - và đã quá **30 ngày** (đủ dài cho bản nháp bỏ dở).
- Hôm nay bước dọn dẹp bỏ qua `assets/`, nên phải thêm điều kiện riêng cho loại này.
- Truy vấn chọn artifact và lệnh xoá dòng chạy **trong cùng write transaction** của bước dọn dẹp. Tệp bị xoá sau khi commit.
- Nếu tệp đã bị dọn mà bản nháp vẫn trỏ tới:
  - Lưu bị từ chối, với thông báo rõ ràng nêu watermark hoặc font bị thiếu, để người dùng thêm lại.
  - Khi UI khôi phục bản nháp có artifact `library_materialize` bị thiếu, UI chép lại từ thư viện nếu mục thư viện vẫn còn. Nếu không còn, UI giữ nguyên bản nháp, và lúc Lưu sẽ hiện thông báo ở trên.

**Bật/tắt slot khi đóng băng và khi áp preset:**
- Mọi slot đều thành một `Watermark`, kể cả slot tắt, như hôm nay. Render bỏ qua watermark tắt.
- Slot thư viện: `enabled = slot.enabled`.
- Slot nằm sẵn: `enabled = slot.enabled and inline.enabled`.

**Ảnh giữ tỉ lệ chỉ khi có `placement`:**
- Watermark ảnh có `placement`: render và xem trước co ảnh vừa khung, giữ tỉ lệ, đặt giữa.
- Watermark ảnh chỉ có `rect` (dữ liệu cũ hoặc "tự do"): giữ nguyên như hôm nay. Render vẫn dùng `scale=w:h`, xem trước vẫn dùng `object-fill`, và argv của render không đổi một byte.
- Mục này ghi đè câu "Render phải đổi để giữ tỉ lệ" ở 7.6.

**Nâng cấp và quay lại bản cũ:**
- Bản sao lưu DB trước migration là cách quay lại **duy nhất**. Migration không có bước đảo ngược.
- Không ghi song song danh sách watermark kiểu cũ. Preset đã lưu lại theo dạng slot mới sẽ mất watermark nếu quay về bản app cũ.

## 8. Để người code tự quyết

- Bố cục chi tiết, chữ trên nút, biểu tượng. Dùng component và icon đã có.
- Cách tính khung watermark chữ từ cỡ chữ. Có thể dùng phép đo text đang có trong `subtitles.py` / `cover.ts`.
- Số và tên migration, tên bảng phụ nếu cần.
- Kiểm thử: theo mẫu của kho giọng mẫu. Thêm test cho đóng băng (dùng thư viện, tính `rect` theo tỉ lệ khung, đổi revision giữa chừng), chặn xoá khi đang dùng, áp kiểu giữ `user_style_fields`, và giao diện các trang mới.
