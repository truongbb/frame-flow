# Kho giọng mẫu riêng và cho thấy preset trong màn chỉnh video

Ngày: 25/12/2026. Trạng thái: thiết kế chờ duyệt (đã qua builder check và 4 lượt reviewer độc lập).

## 1. Ý định và lý do

Người dùng thấy rối khi chỉnh video:

- Không biết video đang dùng preset nào. Màn chỉnh video không hiện preset ở đâu cả. Engine có lưu
  `source.preset_id/preset_revision` nhưng giao diện không đọc.
- Bảng Âm thanh có ô "Chọn audio mẫu đã lưu…" liệt kê **preset**, nhưng chỉ chép đoạn giọng. Người
  dùng không biết các phần khác của preset (vùng OCR, kiểu chữ…) có được áp hay không, và chỉnh chúng
  ở đâu.
- Thực tế người dùng đang dùng preset làm **kho giọng mẫu**. Ba preset thật đều là thiết lập mặc
  định cộng một đoạn giọng (`male-reference-voice-15s`, `Female-voice-reference-15s`, `Thu-nut-luu`).

Cách preset hoạt động hôm nay:

- Preset chỉ được áp một lần, khi tạo lô. Lô giữ một bản đóng băng (`batch.applied_preset`).
- Mỗi video nhận bản sao của chế độ lấy phụ đề, vùng OCR, kiểu chữ, vùng che, watermark, phối nhạc,
  giọng, dịch và canh giọng (`services/presets.py` `seed_source_from_batch`).
- Lô còn dùng preset để quyết định tách nhạc và chạy tự động tới đâu (`jobs/chains.py`). Sửa preset
  sau đó không đổi video cũ.
- "⋯ → Áp dụng preset…" trong màn chỉnh video áp gần hết. Nó bỏ qua FPS lấy mẫu, khoảng gộp OCR,
  mô hình OCR/ASR, font và watermark ảnh. Nó không ghi lại preset nào đã áp, và giữ nguyên giọng của
  video.

Người dùng quyết định làm cả hai việc:
1. Tách giọng mẫu thành **kho giọng mẫu riêng**, chọn được khi tạo lô và khi chỉnh video.
2. **Cho thấy và chọn preset** ngay trong màn chỉnh video, kèm trạng thái "giống preset" hay "đã sửa"
   cho từng nhóm thiết lập.

## 2. Mục tiêu

- Có trang **"Giọng mẫu"** riêng trên thanh điều hướng: liệt kê, nghe, tải lên (kèm lời thoại),
  đổi tên, sửa lời thoại, xoá.
- Preset không còn chứa tệp giọng mà **trỏ tới một giọng trong kho** (không bắt buộc).
- Bảng Âm thanh của video chọn giọng **từ kho giọng mẫu**, không còn liệt kê preset. Khi tải một
  đoạn giọng mới, có ô "Lưu vào kho giọng mẫu".
- Màn tạo lô có ô chọn giọng, mặc định là giọng của preset đã chọn.
- Thanh trên của màn chỉnh video có **nhãn preset**, bấm vào mở bảng tóm tắt theo nhóm thiết lập.
- "Áp dụng preset" từ màn chỉnh video áp đủ mọi thiết lập cấp video mà engine cho phép, kể cả giọng
  của preset. Khi lưu, app ghi lại preset đã áp.
- Các dòng giải thích ở màn tạo lô và trong hộp thoại nói đúng những gì preset điền.

## 3. Không làm

- Không cho video tự đi theo preset (liên kết sống). Vẫn giữ cách "chép một bản".
- Không so khung phụ đề, vùng che, watermark, font và đoạn giọng mẫu trong nhãn "đã sửa". Người
  dùng đã chọn **chỉ so các phần ổn định** (xem §6.3).
- Không áp font và watermark ảnh của preset từ màn chỉnh video. Engine từ chối tài sản thuộc thư viện
  preset gắn vào video (`services/editor/save.py:50-70`), và muốn hỗ trợ thì phải chép tệp vào dự án.
  Khi tạo lô hai thứ này vẫn được áp như cũ. Trong màn chỉnh video, app ghi rõ "chỉ áp khi tạo lô".
- Không đổi mức chạy tự động hay chính sách tách nhạc của từng video. Đó vẫn là thiết lập cấp lô.
- Không sửa việc "Lưu thành preset" đặt cứng `auto_run_until = preview_rendered`. Ngoài phạm vi.
- Không đổi giới hạn 3–15 giây hay cách lưu tệp giọng (WAV 24 kHz mono PCM16 kèm lời thoại).

## 4. Không được xảy ra

- Mất giọng mẫu của người dùng khi chuyển dữ liệu, khi xoá preset, hay khi một tệp bị thiếu.
- Lô, video, lần chạy AI cũ không đọc được nữa. Mô hình dữ liệu ở chế độ chặt
  (`domain/types.py:12`, `extra="forbid"`): đổi tên hay bỏ một trường JSON là làm hỏng các dòng cũ.
- Nhãn "đã sửa" bật cho hầu hết video, tức là nhãn vô dụng.
- Chạy tự động một preset nhân bản giọng mà không có giọng, rồi bị từ chối ở bước lồng tiếng
  (`services/source_start.py:137-153`) mà không báo trước.

## 5. Các hướng đã cân nhắc

| Hướng | Mô tả | Đánh đổi |
|---|---|---|
| **A (đã chọn)** | Bảng `voices` mới, **giữ nguyên mã** của giọng cũ. Preset trỏ tới giọng qua trường cũ `voice.reference_asset_id`, giờ có nghĩa là "mã giọng trong kho". Nhãn preset chỉ so các nhóm ổn định với preset hiện tại. | Không phải viết lại JSON nào. Lô, video và công cụ AI cũ vẫn chạy. Tên trường hơi lệch nghĩa, xử lý bằng ghi chú trong code. |
| B | Dùng lại `preset_assets` với `owner_preset_id = NULL`, thêm cột tên. | Ít bảng hơn, nhưng `ON DELETE SET NULL` đã sinh ra các dòng mồ côi trông giống giọng trong kho. Không tách bạch được hai khái niệm. |
| C | Như A, nhưng lưu thêm bản chụp preset cho từng video để so mọi thứ. | Tốn thêm cột và logic, mà so khung/vùng che lại gây nhiễu. Người dùng đã chọn chỉ so các phần ổn định, nên không cần. |

Người dùng chọn: tách kho giọng (A) và nhãn preset chỉ so các phần ổn định.

## 6. Thiết kế

### 6.1 Dữ liệu và chuyển dữ liệu (engine)

**Bảng mới** qua migration `0019_voice_library.sql`, đồng thời tăng `SCHEMA_VERSION` lên 19:

```sql
CREATE TABLE voices(
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
  rel_path TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
  transcript TEXT NOT NULL CHECK (length(transcript) BETWEEN 1 AND 500),
  created_at TEXT NOT NULL,   -- cùng CHECK định dạng thời gian như các bảng khác
  updated_at TEXT NOT NULL
);
```

Tên **không** cần duy nhất.

**Chuyển dữ liệu (chỉ SQL, trong một transaction):**

- Với mỗi dòng `preset_assets` có `kind='voice_reference'` **đang được một preset trỏ tới**
  (`json_extract(presets.voice_json,'$.reference_asset_id') = preset_assets.id`), chèn vào `voices`:
  - **cùng `id`**, cùng `rel_path`, `sha256`, `size_bytes`, `transcript`;
  - `name` = `substr(trim(MIN(tên preset trỏ tới nó)), 1, 120)`, và `'Giọng mẫu'` nếu kết quả rỗng.
    Tên preset không có giới hạn độ dài (`0001_core.sql:5`), mà migration lỗi thì engine không khởi
    động được (`db/migrate.py:20-38`);
  - chỉ chèn dòng có lời thoại dài 1–500 ký tự. Bảng cũ đã ép điều này bằng CHECK ở migration 0007,
    nhưng vẫn lọc để migration không bao giờ hỏng;
  - `created_at = updated_at` = `created_at` của dòng cũ.
  Sau đó xoá các dòng `preset_assets` đã chuyển.
- Sửa test đang đặt cứng `migrate(db) == 18` (`tests/engine/test_voice_engine_selection.py:61`).
- Dòng `voice_reference` **không preset nào trỏ tới** phần lớn là các lần tải bị thay thế
  (`ai/setup_tools.py:286-298`). Giữ nguyên, không chuyển, không xoá. Từ nay
  `GET /presets/{id}/assets` không liệt kê `voice_reference` nữa. Dữ liệu thật của người dùng
  không có dòng nào như vậy (2 dòng, cả 2 đều được trỏ tới).
- **Không di chuyển tệp.** Migration chỉ chạy được SQL (`db/migrate.py:23-31`). Giọng cũ vẫn ở
  `presets/<pid>/assets/<id>.wav`. Giọng mới tải lên lưu ở `voices/<id>.wav`.
- Tệp bị thiếu không làm hỏng migration. API báo `needs_replacement` như hiện nay.
- JSON của `presets.voice_json`, `batches.applied_preset_json` và
  `source_videos.localization_settings_json` **không đổi**. `voice.reference_asset_id` giờ có nghĩa là
  mã giọng trong `voices`. Cập nhật ghi chú ở `domain/preset.py:46` cho đúng nghĩa mới.

**Xoá preset** (`db/repositories/presets.py:64-79`): không còn xoá giọng. Từ nay một preset chỉ còn
sở hữu font và watermark. `_refs(preset)` không được tính `voice.reference_asset_id` là tài sản preset
nữa.

**Xoá giọng:**
- Quét mọi preset có `voice.reference_asset_id` bằng mã giọng đó, đặt về `null` và tăng `revision`.
  Không có khoá ngoại nên phải quét JSON.
- Xoá dòng `voices`, rồi xoá tệp sau khi commit.
- Không ảnh hưởng tới video và lô đã tạo: chúng giữ bản sao riêng trong dự án.

**Mọi chỗ đang đọc giọng từ `preset_assets` phải chuyển sang `voices`:**

Engine:
- `services/presets.py` `prepare_preset_freeze` (khoảng dòng 150-160): chép giọng vào dự án khi
  tạo lô. `copy_preset_asset` dùng `asset.kind` và `asset.transcript`, mà dòng `voices` không có
  `kind`, nên cần một hàm chép giọng từ kho, hoặc một lớp chuyển đổi.
- `db/repositories/presets.py:52,68` (`_refs`).
- `api/routes/presets.py:69-72,86-87,198-200,266` (`_referenced`, `_view`, route tải tệp).
- Kiểm tra `validate_voice_reference` ở `services/editor/save.py:109`.
- Công cụ AI: xem §6.6.

Giao diện:
- `features/presets/PresetEditor.tsx:205-224,466`
- `PresetAssetField.tsx:85-103` (`ReferenceVoiceField`)
- `features/presets/api.ts:16-21,31`
- `features/editor/model.ts:616-630` (`withServerReference`)
- `AudioPanel.tsx:125-155`

`diagnostics.py`, `acceptance/` và `jobs/` không đọc giọng của preset.

### 6.2 API giọng mẫu (engine)

| Route | Việc |
|---|---|
| `GET /voices` | Danh sách: `id, name, transcript, sha256, duration_ms, needs_replacement, used_by` (tên các preset đang trỏ tới), `created_at, updated_at`. |
| `POST /voices` | Multipart `file, name, transcript`. Cùng kiểm tra và chuyển đổi như `_upload_reference` hôm nay (FFmpeg, 3–15 giây, WAV 24 kHz). Lưu ở `voices/<id>.wav`. |
| `PATCH /voices/{id}` | Đổi `name` và/hoặc `transcript` (1–500 ký tự). Tăng `updated_at`. |
| `DELETE /voices/{id}` | Như §6.1. |
| `GET /voices/{id}/content` | Trả tệp. Làm theo route hiện có (`api/routes/presets.py:259-286`): `normalize_rel_path`, `resolve(strict=True)`, `is_relative_to` với một trong hai gốc `presets/` hoặc `voices/` của thư mục dữ liệu app, kiểm `size_bytes`, MIME cố định, `nosniff`, `no-store`. |

- `POST /presets/{id}/assets` từ chối `kind=voice_reference` với thông báo rõ ràng (dùng
  `/voices`).
- Khi tạo preset, hoặc khi sửa preset **mà đổi** `voice.reference_asset_id`, mã đó phải có trong
  `voices`, nếu không thì trả lỗi kiểm tra. Một mã cũ đã mất không được chặn việc sửa các trường
  khác của preset.
- Sinh lại `schema.d.ts` cho giao diện.

### 6.3 Preset trong màn chỉnh video

**Dữ liệu:**
- Chi tiết video (source view) trả thêm `preset_id` và `preset_revision`, vốn đã có trong
  `source_videos`.
- Route mới `PUT /sources/{id}/applied-preset` với `{preset_id, preset_revision}` để ghi preset
  đã áp. Không gộp vào `SetupPut`, vì Lưu có nhiều bước: setup, giọng, extraction, editor
  (`studio-store.ts:279-349`). Nếu ghi ở bước đầu thì một bước sau lỗi sẽ để lại video "đã áp" mà
  thực ra mới áp một nửa.
  - Giao diện ghi lại `preset_revision` **lúc bấm Áp dụng**, không phải lúc Lưu. Nếu preset bị sửa
    ở giữa hai lúc đó, nhãn vẫn báo đúng "Preset đã được sửa sau khi áp".
  - Lưu gọi route này **ở bước cuối**, chỉ khi mọi bước trước đều thành công. Route không tăng
    `editor_revision`.
  - Dấu chờ ghi tính là một thay đổi chưa lưu: thêm vào `selectUnsaved` (`studio-store.ts`
    khoảng dòng 139-149). Nhờ đó Lưu bật, có huy hiệu "chưa lưu" và có cảnh báo khi rời màn hình,
    kể cả khi mọi giá trị trùng với hiện tại. Không thêm vào `selectDirty`, vì chỉ ghi nhận preset
    thì không cần chặn nút Chạy.
  - "Bỏ thay đổi" (`discardAll`) và `reloadDiscarding` bỏ luôn dấu chờ ghi.
  - Preset đã bị xoá trước khi Lưu: route trả 404. Đây là **lưu thành công một phần**:
    - các thay đổi khác đã lưu;
    - dấu chờ ghi bị xoá để Lưu không bật mãi;
    - app báo "Đã lưu. Preset đã bị xoá nên không ghi nhận preset cho video", và giữ nguyên
      `preset_id` cũ.
    `SavePart` (`save-model.ts:93-99`) chỉ dùng cho kết quả thất bại, nên trường hợp này là kết quả
    `ok: true` kèm một trường thông báo mới, không phải một giá trị `SavePart`.

**Nhãn trên thanh trên** (đặt cạnh `ModeSelect` trong `TopBar.tsx`):

| Trạng thái | Chữ |
|---|---|
| Video không có `preset_id` | "Không dùng preset" (chữ mờ) |
| Preset có và các nhóm đều giống | "Preset: {tên}" |
| Có nhóm khác | "Preset: {tên} · khác {n} mục" |
| `preset.revision` > `source.preset_revision` | thêm dấu "Preset đã được sửa sau khi áp" |
| `preset_id` không còn tồn tại | "Preset đã bị xoá" |

**Bấm vào nhãn** mở một popover:

```
Preset: Kênh A                         [Áp dụng preset khác…]
─────────────────────────────────────────────────────────────
Kiểu chữ                    Giống preset          → Chữ
Lấy phụ đề (OCR/ASR)        Khác preset           → Phụ đề
Giọng mẫu                   Giống preset          → Âm thanh
Dịch và tốc độ đọc          Khác preset           → Âm thanh
Phối nhạc                   Giống preset          → Âm thanh
─────────────────────────────────────────────────────────────
Không so: khung phụ đề, vùng che, watermark, font
(chỉnh riêng cho từng video).
Chỉ áp khi tạo lô: tách nhạc, chạy tự động tới, font, watermark ảnh.
[Áp lại preset]   [Lưu thành preset…]
```

- Mỗi dòng có nút nhảy tới đúng bảng (`setPanel`).
- "Áp lại preset" chỉ hiện khi có nhóm "Khác preset" hoặc preset đã được sửa sau khi áp.
- Chữ là "Khác preset" chứ không phải "Bạn đã sửa": AI auto và nút sửa nhanh câu quá dài cũng có thể
  đổi giá trị, và điều người dùng cần biết là video có còn giống preset hay không.
- "Áp dụng preset…" và "Lưu thành preset…" **chuyển khỏi menu ⋯** vào popover này.

**So sánh:** so **bản nháp hiện tại** với **giá trị hiện tại của preset**, nên nhãn đổi ngay khi
người dùng sửa. Các nhóm ổn định:

| Nhóm | Trường so | Bảng |
|---|---|---|
| Kiểu chữ | `render_spec.subtitle_style` trừ `font_artifact_id` và `font_size_px`. Cỡ chữ tự đổi theo khung phụ đề khi vẽ khung lần đầu (`setup-boxes.ts:58-59`), tức là cũng chỉnh riêng cho từng video. | Chữ |
| Lấy phụ đề | `mode, sample_fps, ocr_merge_gap_ms`, và chỉ mã mô hình dùng cho chế độ đó (OCR với `ocr`, ASR với `asr`, cả hai với `hybrid`). Mã `null` được coi là mô hình mặc định, vì form tự điền mặc định (`extraction-form.ts:16-22`). | Phụ đề |
| Giọng mẫu | Chỉ `sha256` của giọng video so với giọng kho mà preset trỏ tới. Không so lời thoại, để sửa lời thoại trong kho không làm mọi video đổi trạng thái. Preset không có giọng thì dòng này ghi "Preset không chọn giọng" và không tính vào n. | Âm thanh |
| Dịch và tốc độ đọc | `translation_profile.glossary`, `fitting.max_speed, allow_gap_borrow, auto_shorten` | Âm thanh |
| Phối nhạc | `render_spec.audio` | Âm thanh |

`voice.provider` **không so**, vì engine giọng hiệu lực của video ghi đè nó
(`domain/voice_engine.py:57-63`).

Hai quy tắc khi so:
- **Chuẩn hoá phía preset** bằng `completeRenderSpec` như `applyPreset` đang làm
  (`features/sources/video-setup-model.ts:160`). Nếu không, JSON preset thiếu trường sẽ báo "Khác preset" sai.
- **Giọng vừa chọn mà chưa lưu** chỉ là một `File`, chưa có `sha256`. Khi đó so bằng mã giọng kho
  mà tệp đó đến từ. Bản đồ `libraryPicks` hiện là một WeakMap riêng trong `AudioPanel.tsx:32`, nên
  phải chuyển vào store (hoặc export) để nhãn đọc được. "Áp dụng preset" khi đặt giọng của preset
  cũng phải ghi tệp đó vào bản đồ. Một tệp tải lên ngoài kho thì là "Khác preset".

**"Áp dụng preset"** (`applyPreset` ở `video-setup-model.ts`, `applyPresetValue` ở store):
- Áp thêm `sample_fps, ocr_merge_gap_ms, asr_model_id, ocr_model_id` vào `extraction.form`. Chỉ
  cần sửa phía giao diện: Lưu đã gửi cả form qua `PUT /sources/{id}/extraction-config`
  (`studio-store.ts:337-349`, `api/routes/sources.py:124-216`). `null` trong preset nghĩa là mô
  hình mặc định.
- Nếu mô hình OCR/ASR của preset **chưa được cài**: giữ mô hình hiện tại của video, và ghi chú trong
  hộp thoại "Mô hình {tên} của preset chưa cài, video giữ mô hình hiện tại". Nếu không làm vậy,
  `validateExtractionForm` (`features/sources/extraction-form.ts` khoảng dòng 33-41) sẽ khoá cả nút Lưu.
  Nhóm "Lấy phụ đề" khi đó vẫn là "Khác preset", và popover ghi lý do: mô hình của preset chưa cài.
- Nếu preset có giọng: đặt giọng đó làm giọng chờ lưu, giống khi chọn từ kho. Lưu sẽ chép giọng vào
  dự án.
- Ghi lại `{preset_id, preset_revision}` để gửi ở bước cuối của lần Lưu kế tiếp (xem trên). Bỏ thay
  đổi thì bỏ luôn dấu.
- Sửa dòng giải thích của hộp thoại cho đúng những gì được áp và những gì chỉ áp khi tạo lô.

**"Lưu thành preset":** nếu giọng của video trùng một giọng trong kho (cùng `sha256`, như nhãn preset;
nhiều giọng trùng thì ưu tiên giọng cùng lời thoại) thì preset mới trỏ tới giọng đó. Nếu không, hộp thoại ghi "Giọng của video chưa có trong kho, preset
sẽ không có giọng".

### 6.4 Trang "Giọng mẫu" (giao diện)

- Mục mới trên thanh điều hướng, ngay dưới "Preset". Route `/voices`.
- Dùng bố cục danh sách giống `PresetsPage`. Mỗi giọng hiện:
  - tên, độ dài, lời thoại;
  - nút nghe;
  - "Dùng trong: preset A, B";
  - cảnh báo "Cần thay" khi `needs_replacement`.
- Thao tác: tải giọng mới (tệp, tên, lời thoại; có thể nhập lời thoại từ tệp như
  `transcriptFromFile`), đổi tên, sửa lời thoại, xoá.
- Xoá có hộp xác nhận. Nếu giọng đang được preset dùng thì ghi rõ "Preset A, B sẽ không còn giọng.
  Video đã tạo không bị ảnh hưởng".
- Trạng thái trống: "Chưa có giọng mẫu nào", kèm nút tải lên.

### 6.5 Preset editor, màn tạo lô, bảng Âm thanh

**Preset editor:**
- Phần giọng mẫu thay bằng ô chọn giọng từ kho, có lựa chọn "Không chọn giọng" và nút nghe.
- Bỏ phần tải giọng lên trong preset, thay bằng liên kết "Quản lý giọng mẫu" tới `/voices`.

**Màn tạo lô** (`BatchIntakePage.tsx`):
- Dưới ô preset, hiện tóm tắt preset đã chọn: chế độ lấy phụ đề, có khung phụ đề hay chưa, giọng,
  tốc độ tối đa, chạy tự động tới đâu, tách nhạc.
- Ô **"Giọng mẫu"** chỉ hiện khi đã chọn preset:
  - mặc định là giọng của preset;
  - đổi được sang giọng khác trong kho, hoặc "Không có giọng".
- Không chọn preset thì không có ô giọng; giọng chọn cho từng video trong màn chỉnh video như hiện nay.
- API tạo lô nhận thêm `voice_override` (chỉ hợp lệ khi có `preset_id`):
  - không gửi: dùng giọng của preset;
  - `{"voice_id": null}`: không có giọng;
  - `{"voice_id": "<mã>"}`: dùng giọng đó.
  `prepare_preset_freeze` đóng băng preset với giọng đã chọn, nên bản `applied_preset` của lô và
  `localization_settings` của video phản ánh giọng thật được dùng.
- Tránh tranh chấp: `commit_preset_freeze` (`services/presets.py:213-222`) hiện chỉ kiểm revision của
  preset. Nó phải đọc lại dòng `voices` trong transaction commit và so `sha256`, `updated_at` với lúc
  chuẩn bị. Khác thì trả xung đột để người dùng thử lại. Nếu giọng bị xoá trong lúc chép tệp, việc
  chép lỗi cũng trả cùng lỗi đó.
- Nếu preset dùng engine nhân bản giọng, chạy tự động, mà không có giọng, màn tạo lô báo trước:
  "Bước lồng tiếng sẽ dừng cho tới khi bạn chọn giọng cho từng video".

**Bảng Âm thanh** (`AudioPanel.tsx`, `ReferenceVoice.tsx`):
- Ô "Giọng mẫu" liệt kê giọng từ `GET /voices` thay vì preset.
- Chọn một giọng thì tải tệp và đặt làm giọng chờ lưu, như luồng hiện tại.
- Giọng đang dùng được chọn sẵn bằng cách khớp `sha256`, tra thẳng trong kho. Nhiều giọng trùng thì
  ưu tiên giọng cùng lời thoại.
- Khi tải đoạn giọng mới: ô "Lưu vào kho giọng mẫu", kèm ô tên (mặc định là tên tệp bỏ đuôi). Khi lưu,
  app gọi `POST /voices` trước, rồi dùng giọng đó cho video. Nếu lưu vào kho thất bại thì không lưu
  giọng cho video, và hiện lỗi.
- Dòng gợi ý "Mở Preset để cập nhật…" đổi thành "Mở Giọng mẫu…".

### 6.6 Công cụ AI

- `ai/setup_tools.py` `_library`: đọc từ `voices`. Vẫn lọc theo độ dài 3–15 giây và có lời thoại.
- Kết quả `list_voice_references` đổi `preset_name` thành `name`. Mã `asset_id` vẫn là mã giọng, và
  vẫn đúng với các lần chạy cũ nhờ giữ nguyên mã.
- `select_voice_reference` chép giọng từ kho vào dự án.
- Cập nhật cùng lúc:
  - mô tả công cụ ở `ai/tools.py:63-67`;
  - `_voice_library_empty` ("thêm giọng vào kho giọng mẫu");
  - lời nhắc ở `ai/prompts.py:123`;
  - ghi chú ở `ai/media_bridge.py:491-508`.

### 6.7 Chữ hiển thị (vi và en)

- Thêm khoá cho trang Giọng mẫu, nhãn preset, popover và tóm tắt preset ở màn tạo lô.
- Sửa `studio.menu.applyHelp`, `batch.intake.preset` và `studio.audio.libraryReplace`.
- Giọng văn theo các chuỗi hiện có: ngắn, nói điều người dùng làm được.

## 7. Kiểm thử

**Migration (`tests/engine/test_db_migrations.py`):**
- giọng được preset trỏ tới chuyển sang `voices` với cùng mã;
- tên preset dài hơn 120 ký tự hoặc chỉ có khoảng trắng không làm hỏng migration;
- giọng mồ côi giữ nguyên;
- JSON không đổi;
- tệp thiếu không làm hỏng migration;
- hai preset trỏ cùng một giọng thì chỉ sinh một dòng.

**API:**
- CRUD `/voices` (`tests/engine/test_api_presets.py`, `test_voice_reference.py` hoặc tệp mới);
- xoá giọng thì preset về `null` và tăng revision;
- xoá preset giữ giọng;
- preset trỏ tới mã không có trong kho bị từ chối;
- `/presets/{id}/assets` từ chối `voice_reference`.

**Còn lại:**
- Tạo lô với ba dạng `voice_override` (không gửi, `null`, một mã), và giọng đổi giữa lúc chuẩn bị
  và lúc commit thì trả xung đột.
- `PUT /sources/{id}/applied-preset`: ghi preset và revision, không tăng `editor_revision`, preset
  không tồn tại thì trả 404.
- Lưu ở màn chỉnh video:
  - một bước lỗi thì không ghi preset;
  - chỉ áp preset (giá trị không đổi) vẫn ghi;
  - "Bỏ thay đổi" bỏ dấu chờ ghi;
  - preset bị xoá thì lưu một phần và xoá dấu;
  - mô hình chưa cài thì giữ mô hình cũ và Lưu vẫn bật.
- So nhóm: giọng vừa chọn từ kho mà chưa lưu vẫn báo "Giống preset"; preset thiếu trường không báo
  sai.
- Viết lại các test đang dùng giọng trong preset: `preset-editor.test.tsx`, `audio-panel.test.tsx`,
  `test_api_presets.py`, `test_voice_reference.py`, `ai/test_setup_tools.py`.
- AI: `tests/engine/ai/*` cho `_library`, `list/select_voice_reference` đọc từ kho.
- Giao diện (Vitest):
  - so nhóm và các trạng thái nhãn;
  - `applyPreset` áp FPS, mô hình và giọng;
  - lưu thành preset khớp giọng;
  - bảng Âm thanh dùng kho giọng và ô "Lưu vào kho";
  - trang Giọng mẫu;
  - tóm tắt và ô giọng ở màn tạo lô.
- Chạy thử trên app thật: dữ liệu của người dùng sau migration vẫn có đủ 3 giọng (2 giọng có tệp, 1
  preset không có giọng).

## 8. Để người làm tự quyết

- Bố cục chi tiết và thành phần UI, theo hệ thống thiết kế hiện có (`docs/superpowers/specs/2026-12-22-ui-redesign-design.md`).
- Tên hàm và tệp, cách chia module engine, cách đánh số và tách commit.
- Cách tính `duration_ms` (đọc từ WAV như `_library` hiện làm), có cache hay không.
- Đặt lời thoại vào multipart hay JSON cho `PATCH`.
