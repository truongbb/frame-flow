# Ba engine giọng nhân bản: F5, ViZipVoice, VieNeu-TTS

Ngày: 20/12/2026. Trạng thái: thiết kế chờ duyệt (đã qua builder check).

## 1. Ý định và lý do

FrameFlow đang chỉ có một engine nhân bản giọng chạy trên máy là F5. F5 chậm (khoảng 15 giây mỗi câu)
và hay lỗi: mất chữ cuối câu, lặp chữ, phải chờ RAM hoặc ổ đĩa. Người dùng cần **đúng giọng mẫu**
của họ, nên giọng có sẵn trên cloud không thay được.

Ngày 20/12, mình đo 10 câu thật với cùng giọng mẫu 4,95 giây (trang nghe `tts-compare/index.html`
ở worktree Claude):

| | F5 | VieNeu-TTS v3 Turbo | ViZipVoice |
|---|---|---|---|
| Thời gian mỗi câu | ~15 s | ~0,6 s (CPU/ONNX) | ~3,5 s (MPS) |
| RAM tối đa | (lớn, hay phải chờ) | 1,9 GB | 1,18 GB |
| Sai chữ (Whisper) | 7/123 | 8/123 | 5/123 |
| Đầu vào | WAV mẫu + text | chỉ WAV mẫu | WAV mẫu + text |
| Giấy phép | MIT code | Apache 2.0 | Apache 2.0 |

Người dùng nghe và thấy **ViZipVoice giống giọng mẫu nhất**, nhưng muốn giữ cả 3 và đổi được.

## 2. Mục tiêu

- Cả 3 engine dùng được cho mọi chế độ (Manual, AI review, AI auto), đều nhân bản từ giọng mẫu trong
  thư viện.
- **Settings → Workflow** có ô "Engine giọng" áp cho mọi video. Mặc định là ViZipVoice.
- **Setup của từng video** có ô ghi đè engine (mặc định "Theo Settings").
- AI auto và AI review đọc engine hiệu lực của video, không ép F5 nữa.

## 3. Không làm

- Không thêm TTS cloud nhân bản giọng (Gemini voice replication, ElevenLabs…).
- Không cho AI tự đổi engine giữa chừng: mỗi video dùng một engine để giọng nhất quán.
- Không train hay fine-tune model. Không thử VoxCPM2 trong đợt này (5 GB, chưa chắc chạy nổi trên Mac
  16 GB).
- Không tự cắt giọng mẫu. Giới hạn 3–15 giây giữ như cũ cho cả 3 engine.

## 4. Không được xảy ra (anti-goals)

- Cài một engine làm hỏng F5, Whisper hay tách nhạc đang chạy tốt.
- Lặng lẽ dùng engine khác với engine đã chọn (ví dụ chưa cài model thì âm thầm quay về F5).
- Voice gen bằng engine cũ vẫn được coi là hợp lệ sau khi đổi engine.
- Tải model ngầm khi người dùng chưa bấm cài.

## 5. Ràng buộc

- Thư viện app đang mang theo (`runtime-packages`): torch 2.15, torchaudio 2.11, tokenizers 0.23.3,
  transformers 5.24.1, vocos 0.1.0, onnxruntime 1.32, numpy 2.5.
- **VieNeu cần tokenizers < 0.22** (bản 1.0 không có `encode`; lúc đo phải ghim `<0.22`), nên không chạy
  chung tiến trình với bộ thư viện trên được.
- **ViZipVoice không có trên PyPI.** Code nằm ở `github.com/iamdinhthuan/ViZipvoice` (Apache 2.0, gốc
  từ k2-fsa/ZipVoice), model ở Hugging Face `contextboxai/ViZipvoice`. Nó cần thêm `lhotse`, `soe-vinorm`;
  torchaudio phải đọc/ghi qua soundfile vì máy không có torchcodec.
- Ổ đĩa chỉ còn khoảng 7 GB; TTS cần ít nhất 8 GB trống mới chạy. Model chỉ tải khi người dùng bấm cài.
- Model phải đi qua trang Models có ghim hash, như F5 (`media/models/catalog.py`, `install.py`,
  `registry.py`).

## 6. Các hướng đã cân nhắc

- **A. ViZipVoice chạy trong engine như F5, VieNeu chạy ở tiến trình phụ riêng (đã chọn).**
  ViZipVoice dùng chung torch/vocos nên cắm thẳng làm adapter. VieNeu có thư viện riêng, cài khi bấm,
  chạy CPU/ONNX trong tiến trình phụ. Cái giá: thêm một cơ chế quản lý tiến trình phụ.
- **B. Cả hai trong engine, hạ tokenizers.** Ít code nhưng có thể làm hỏng F5/Whisper. Loại.
- **C. Mọi engine kể cả F5 đều ở tiến trình riêng.** Sạch nhất nhưng phải làm lại F5 và có thể cài torch
  hai lần (~1 GB mỗi bản) khi ổ đĩa đã thiếu. Loại.

Người dùng chọn **A** (20/12/2026).

## 7. Thiết kế

### 7.1 Adapter

Thêm hai adapter TTS vào `providers/registry.py`, theo mẫu `tts_f5.py`:

- `vizip_local` (trong engine): nạp model một lần và giữ HeavyModelLease như F5, đi qua
  `local_resources` để chờ tài nguyên, cắt câu, kiểm tra hủy giữa các đoạn, xử lý OOM. Đầu vào: WAV mẫu
  + text mẫu. Thiết bị: MPS nếu có, rơi về CPU khi OOM giống F5.
- `vieneu_local` (tiến trình phụ): engine khởi động một tiến trình Python dùng thư mục thư viện riêng,
  gửi từng câu và nhận WAV. Đầu vào: chỉ WAV mẫu (text mẫu được bỏ qua). Chạy CPU/ONNX.

Cả hai trả audio PCM WAV giống F5 để phần co giãn và ghép audio không phải đổi. Mức `speed` chỉ
hỗ trợ trên engine nào cho phép; engine không hỗ trợ thì `option_keys` không khai báo `speed`.

Để đọc ổn định hơn, học theo repo hearth: **cố định seed** cho mỗi câu, và khi AI yêu cầu gen lại một
câu thì đổi seed (hearth thấy phần lớn lỗi đọc thay đổi theo seed).

### 7.2 Model và thư viện

- Thêm ViZipVoice và VieNeu v3 Turbo vào catalog Models, có URL và sha256 ghim cố định, cài từ trang
  Models như F5.
- Code đọc giọng của ViZipVoice được đưa vào engine (phần infer, ghi rõ nguồn và giấy phép Apache 2.0).
  `lhotse` và `soe-vinorm` thêm vào nhóm thư viện tts-local.
- Thư viện của VieNeu cài vào một thư mục riêng trong app data, từ file lock có hash, chỉ khi người dùng
  cài VieNeu. Tiến trình phụ chạy Python của app ở chế độ `-I` với đúng thư mục đó, không thấy
  `runtime-packages` chung.

### 7.3 Chọn engine

- Settings → Workflow: ô "Engine giọng" gồm ViZipVoice (mặc định), F5, VieNeu-TTS. Mỗi mục hiện trạng
  thái: "Sẵn sàng" hoặc "Chưa cài" kèm nút mở trang Models.
- Setup của video: ô "Engine giọng" có mục "Theo Settings (…)" và 3 engine. Hiện ở cả 3 chế độ.
- Engine hiệu lực = ghi đè của video, nếu không thì giá trị Settings. Trả về trong API video như
  `effective_workflow_mode`.
- Engine hiệu lực chưa cài model: bước TTS dừng với lỗi rõ ràng ("ViZipVoice chưa được cài. Mở Models
  để cài"), không chuyển engine. Ở AI auto, run dừng chờ người dùng.

### 7.4 AI auto và AI review

- `_ai_auto_voice_refusal` (`ai/media_bridge.py`) và `select_library_voice`
  (`ai/setup_tools.py`, đang ghi `provider="f5"`) đọc engine hiệu lực thay vì cố định F5.
- Prompt của AI nói engine đang dùng, và chỉ cho AI gen lại câu lỗi bằng seed khác, không đổi engine.

### 7.5 Đổi engine sau khi đã có voice

Engine là một phần định danh của voice track. Đổi engine (ở Settings khi video không ghi đè, hoặc ở
Setup) làm voice track hiện có hết hiệu lực, giống như khi đổi giọng mẫu. Editor báo "Voice cần gen lại".

## 8. Để người xây dựng quyết định

- Giao thức giữa engine và tiến trình VieNeu (stdin/stdout JSON, socket…), cách khởi động lại khi chết.
- Cách lưu ghi đè engine theo video (cột mới hay nằm trong localization settings) và migration.
- Có tạo provider tương ứng trong Settings → Providers không, hay ánh xạ thẳng engine → adapter.
- Chi tiết seed, chunk size của từng engine.

## 9. Quyết định sau builder check (quyết định của Claude, người dùng kiểm tra khi duyệt)

1. **Video đã có trước bản này giữ F5.** Migration ghi ghi đè engine = F5 cho mọi video đã tồn tại, nên
   voice đã gen không bị coi là cũ. Chỉ video mới theo mặc định Settings (ViZipVoice). Cài mới mà chưa cài
   model ViZipVoice thì bước TTS báo "chưa cài" như 7.3, không tự quay về F5.
2. **Cài thư viện VieNeu dùng cơ chế sẵn có** `optional_runtime.py` (pip `--require-hashes --no-deps
   --target` từ file lock), nhưng vào thư mục riêng của VieNeu và chỉ khi bấm cài ở Models. Chỉ hỗ trợ
   macOS arm64 (app hiện chỉ build `aarch64-apple-darwin`). Cài lỗi thì Models hiện lỗi và cho bấm thử lại;
   thư mục dở dang bị xoá.
3. **URL, sha256 của model và commit ghim của code ViZipVoice** do người lập kế hoạch tra và ghim lúc
   viết plan. Trước khi tải, Models kiểm tra đủ chỗ cho dung lượng model cộng 1 GB dự phòng; ngưỡng 8 GB
   của bước TTS giữ nguyên.
4. **Định danh engine của voice track là provider id** trong `VoiceSettings.provider` (`f5`, `vizip`,
   `vieneu`). Đổi provider id làm voice track hết hiệu lực. Nâng phiên bản model thì theo cơ chế ghim
   model generation đang có của F5.
5. **Chốt engine lúc bắt đầu:** AI run đọc engine hiệu lực khi run bắt đầu và giữ suốt run; job TTS
   ghi engine vào input lúc tạo job. Đổi Settings giữa chừng không ảnh hưởng run/job đang chạy, chỉ áp từ
   lần chạy sau (và làm voice cũ hết hiệu lực theo 7.5).
6. **Seed:** áp cho ViZipVoice và VieNeu nếu model cho đặt seed. F5 giữ nguyên hành vi hiện tại để không
   đổi audio đã duyệt. Engine nào không đặt được seed thì prompt AI không nhắc "đổi seed" cho engine đó.
7. **Text giọng mẫu luôn có:** giọng trong thư viện bắt buộc có transcript khi tải lên, nên không cần tự
   nhận dạng.
8. **"Sẵn sàng"** = model đã cài và nguyên vẹn, cộng thư viện riêng (riêng VieNeu) đã cài. RAM và ổ đĩa
   vẫn kiểm tra lúc chạy như hiện nay, không tính vào trạng thái này.
