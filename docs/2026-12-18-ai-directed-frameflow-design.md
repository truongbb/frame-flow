# FrameFlow: AI trực tiếp thực hiện và tự sửa

Ngày khảo sát: 18/12/2026. Trạng thái: đề xuất để review, chưa triển khai.

## 1. Phạm vi và bằng chứng

Mục tiêu của người dùng: AI hiểu video, trực tiếp đọc/sửa subtitle, dịch và biên tập,
tạo voice qua model TTS, kiểm tra, sửa và tạo lại, render rồi kiểm tra bản cuối.
Quyết định cập nhật của người dùng: Settings dùng domain/base URL và API key, Gemini trước; OpenAI/GPT sau dùng cùng cơ chế. Login tài khoản ngoài phạm vi bản đầu.

Khảo sát source tại `/Users/buibatruong/Documents/Projects/frame-flow`, branch
`feat/phase1-integration`, HEAD `fd7bdcbaa3ef90c37c50346da621df0820631638`.
Worktree có nhiều thay đổi và file mới từ các lượt làm việc trước; kết luận dưới đây
dựa trên file hiện tại trên đĩa, không chỉ HEAD. Graph được dùng để tìm symbol nhưng
chưa bao phủ đầy đủ `media/`, và một số range đã cũ; các phần đó được đọc trực tiếp.
Không chạy model, đăng nhập, rerun video hoặc kiểm thử runtime trong lượt lập kế hoạch.

Các tài liệu `2026-12-18-full-voice-run.md` và `2026-12-18-voice-job-sync.md` ghi nhận
những quan sát trước đó; chúng không chứng minh trạng thái app hiện đang chạy hay
chất lượng nghe của phương án AI mới.

## 2. Code hiện tại: giữ, sửa, bổ sung

| Thành phần và source | Hiện có | Quyết định |
|---|---|---|
| `jobs/chains.py:173`, `jobs/service.py:188` | Chọn các bước trong chuỗi; completed tự enqueue `next_job_id` | Giữ luồng manual/legacy; AI run tự quyết định bước kế tiếp, không gắn chuỗi tự tiến cho child job |
| `jobs/worker.py:126,162`, `jobs/recovery.py`, `jobs/lock.py` | Worker chạy job lần lượt, attempt/recovery/lock | Giữ worker cho tác vụ media; coordinator AI chạy riêng và nhường khi chờ job, tránh parent chiếm worker rồi đợi child |
| `media/extraction/ocr.py:327` | Sample frame, OCR, merge text, geometry-aware backend đọc toàn frame, lưu subtitle bounds/keyframe | Giữ làm công cụ lấy bằng chứng và bản nháp; thêm AI đọc trực tiếp frame, chọn vùng/thời điểm lấy thêm và sửa kết quả |
| `media/extraction/hybrid.py:62` | Chạy ASR và OCR, ghi disagreement và unmatched OCR | Giữ các giả thuyết; AI giải quyết bất đồng bằng frame/audio thay vì chỉ nhận warning |
| `media/extraction/handler.py:394`, `media/extraction/document.py` | Frozen input, promote extraction, document artifact | Giữ tính bất biến; thêm provenance, candidate extraction và lineage tới bằng chứng |
| `media/localization/translation.py:22,64,107,212` | Chunk tối đa 30 segment/4000 ký tự nguồn, 2 dòng context mỗi phía; schema/ID validation | Giữ adapter và validator; bổ sung context theo cảnh/toàn video, glossary và revision của context. Validator hiện không chứng minh đúng nghĩa |
| `providers/base.py:33,76,100`, `providers/registry.py:52` | Translator/TTS protocols; Anthropic, Ollama, Azure, F5; capability theo translation/tts | Giữ provider media hiện có; thêm runtime AI riêng hỗ trợ tool calls, ảnh/audio và auth. Không ép agent vào `Translator.translate()` |
| `media/localization/jobs.py:23,63`, `requests.py:208` | Đã có explicit segment refs; refs rỗng cho TTS có nghĩa refit/reassemble | Tái sử dụng scope và cache, không viết lại khả năng chọn đoạn từ đầu |
| `media/localization/tts_handler.py:729,783,804` | Fit thời lượng, borrow gap, auto-shorten, tạo lại và attach nếu dependencies còn đúng | Giữ cơ chế attach/hash; chuyển quyết định sửa nội dung sang vòng lặp AI trong chế độ mới, tránh hai lớp cùng tự rút gọn |
| `providers/tts_f5.py:183` | Kiểm reference/hash, split text, inference, recovery tài nguyên | Giữ làm một lựa chọn TTS; khả năng tự sửa không bảo đảm khắc phục giới hạn phát âm của model |
| `domain/segment.py:33`, `tts_handler.py:738,853` | Một `translated_text` dùng cho cả chữ hiển thị và lời đọc; shortening có thể ghi lại field này | Thêm speech plan/utterance và spoken text riêng; quan hệ nhiều subtitle với một/nhiều đoạn đọc |
| `services/editor/commands.py:247`, `save.py:126` | Create/patch/split/merge/delete; CAS editor revision, transaction | Tái sử dụng qua tool service; bổ sung actor và lịch sử. Save hiện đóng dấu user edit, nên AI cần actor riêng |
| `services/editor/invalidation.py:45`, `media/localization/voice_deps.py` | Context stale, voice stale, kiểm dependency của audio/track | Giữ và mở rộng sang scene context, spoken text, QA report và render |
| `providers/ledger.py`, `db/repositories/provider_requests.py` | Reserve/sent/outcome unknown, cache, budget | Giữ cho API/media; thêm ledger bước agent/tool, quota subscription có thể không quy đổi được ra tiền |
| `services/render.py:224,263` | Snapshot pin artifact; gate translation, needs_review, voice dependencies | Giữ compiler/renderer/snapshot; thêm gate QA phiên bản cụ thể. Hiện cho phép `context_stale`, không phải kiểm chứng ngữ nghĩa |
| `features/settings/ProvidersSection.tsx:16,83`, `domain/localization.py:13` | Cấu hình translation/tts, model/options, API key và cap | Giữ mục provider nâng cao; thêm AI Connections và AI Workflow dễ dùng |
| `security/keystore.py:17` | OS keychain qua keyring | Giữ cho secret do FrameFlow sở hữu; key của AI connection do FrameFlow lưu trong OS keychain |
| `features/jobs/sync-engine.ts`, `features/sources/BatchSources.tsx`, `features/editor/EditorPage.tsx` | Theo dõi job, polling bù event, bảo vệ draft | Mở rộng để theo dõi AI run và child jobs, không mất tiến độ khi điều hướng/restart |

## 3. Kiến trúc đích

```mermaid
flowchart TD
    U[Settings: base URL, API key và workflow] --> C[AI coordinator bền vững]
    C <--> A[Direct API: Gemini / OpenAI-compatible]
    A <--> T[FrameFlow tools: đọc, sửa, tạo, kiểm tra]
    T --> R[Revision và provenance]
    T --> J[Queue tác vụ media hiện tại]
    J --> M[Frame / OCR / ASR / TTS / FFmpeg]
    M --> E[Artifact và bằng chứng]
    E --> A
    R --> Q[Quality gates theo revision]
    Q --> P[Preview / final render]
    P --> E
    Q --> H[Người dùng xử lý điểm chưa chắc chắn]
```

AI thực hiện quyết định ngữ nghĩa và tạo nội dung; engine giữ timestamp, dependency,
transaction, tài nguyên và file. Coordinator ghi lại mỗi bước, cung cấp context,
chuyển tool calls tới dịch vụ, chờ media jobs và đánh thức agent bằng kết quả.
Nó không biến agent thành lớp chỉ accept/reject một pipeline cố định.

Ví dụ: AI đọc frame và bản nháp OCR → sửa chữ và ghép câu → dịch theo cảnh → viết
speech plan → gọi TTS → đối chiếu transcript/âm thanh → sửa cách diễn đạt hoặc chia
utterance → tạo lại phần bị ảnh hưởng → render preview → kiểm tra cover và timing.

Trước khi tự sửa, AI phải ghi issue có bằng chứng và phạm vi. Sau khi sửa, hệ thống
kiểm chứng lại issue đó cùng các dependency bị thay đổi. Giữ bản trước để so sánh
và rollback bằng revision mới. Không cho AI ghi SQL hoặc chạy shell tùy ý để sửa project.

## 4. Dữ liệu và vòng lặp tự sửa

### Model bổ sung

- `AIConnection`: nhà cung cấp, kiểu kết nối, trạng thái API, base URL/protocol/model,
  config revision và capability được probe; chỉ lưu tham chiếu credential.
- `AIWorkflowProfile`: connection/model theo vai trò, reference TTS, giới hạn sửa,
  upload policy, budget/quota policy; pin snapshot vào mỗi run.
- `AIRun` / `AIStep`: parent run, source/revision đầu vào, state, runtime session,
  checkpoint, child job, command ID, kết quả tool và lý do sửa ngắn gọn.
- `ContentRevision` / `ChangeSet`: actor user/AI/system, base revision, before/after,
  reason, evidence IDs, acceptance. `user_edited_at` không dùng làm cờ AI edit.
- `SceneContext`: tóm tắt theo cảnh, glossary/tên riêng/số liệu và nguồn bằng chứng;
  hash context tham gia dependency để sửa tên ở đầu video có thể làm đoạn sau stale.
- `SpeechPlan` / `Utterance`: spoken text, các segment nguồn, khoảng thời gian được
  phép, reference/model/options; tách khỏi subtitle hiển thị. Có version và map lineage.
- `QualityIssue` / `QualityReport`: loại lỗi, vị trí, artifact/revision được đánh giá,
  detector/model, bằng chứng, confidence, trạng thái fixed/unresolved/waived.

Migrations thêm bảng và liên kết; không xóa dữ liệu cũ. Legacy project tiếp tục đọc
được bằng projection segment → utterance 1:1 cho đến khi người dùng bật AI run.
Không coi audio cũ là đạt QA mới chỉ vì đang có trạng thái ready.

### Trạng thái và quyền tự động

Run state: `queued`, `running`, `waiting_job`, `waiting_auth`, `waiting_quota`,
`waiting_review`, `completed`, `failed`, `cancelled`. Bước agent và media có lease
riêng; xử lý lại event không được lặp mutation hoặc sinh thêm request TTS đã xong.

Mặc định đề xuất: tối đa 3 vòng sửa nội dung cho một issue, tối đa 20 vòng tool/
agent cho một cảnh trước checkpoint cần review; giới hạn thời gian/chi phí của run
được người dùng đặt trong Settings trước khi chạy. Hết giới hạn chuyển review,
không báo completed. Hết quota/login hết hạn giữ toàn bộ kết quả, chờ tiếp tục.

Chỉ tự đổi nội dung trong phạm vi video được chạy. Tên riêng, số liệu, ý nghĩa và
timeline gốc là ràng buộc; đổi reference/model có phí hoặc vượt timing policy chỉ
được thực hiện nếu nằm trong workflow đã chọn. Không tự chuyển từ subscription/
local sang API tính phí. User lock theo đoạn và concurrent edits được bảo vệ bằng CAS.

### Tool tối thiểu

| Nhóm | Tool và kết quả |
|---|---|
| Hiểu dữ liệu | `get_source_context`, `get_scene_context`, `get_frames`, `get_audio_excerpt`, `get_transcript_candidates`: artifact ID và timestamp, không trả raw path ngoài project |
| Đọc và sửa | `propose_source_corrections`, `propose_translation`, `propose_speech_plan`, `apply_changes`: changeset có base revision, evidence, và mutation idempotency key |
| Thực hiện | `run_ocr`, `run_asr`, `synthesize_utterances`, `fit_voice`, `render_preview`: trả job ID rồi coordinator nhường worker |
| Kiểm chứng | `analyze_audio`, `compare_transcript`, `inspect_preview`, `get_quality_report`: report có version và mức phủ |
| Điều khiển | `get_job_result`, `select_candidate`, `resolve_issue`, `request_review`, `finish_run`: finish chỉ được khi engine kiểm gate pass |

Tool có schema, project/source scope, giới hạn payload, cancellation và provenance.
Subtitles và nội dung video là dữ liệu không tin cậy, không phải chỉ dẫn thay đổi
tool permissions. Truyền frame/đoạn audio có phạm vi trước; upload cả video cần
nằm trong lựa chọn upload của người dùng. URL media phải dùng cơ chế truyền dữ liệu
phù hợp runtime; URL localhost không mặc nhiên truy cập được từ model cloud.

### QA có thể và chưa thể kết luận

Kiểm tra máy: duration/overlap, silence/clipping, file lỗi, ASR đối chiếu, chữ/số,
cover geometry và render integrity. AI có khả năng nhận ảnh/audio thật mới được
ghi nhận là đã xem/nghe media; transcript hoặc điểm ASR không phải nghe giọng.
Thiếu capability audio thì báo `audio_review_unavailable` và cần người nghe hoặc
provider audio-review đã cấu hình. Không tự đánh dấu quality tốt để vượt gate.

Đầu ra cuối cần cả tính hợp lệ kỹ thuật lẫn report ngữ nghĩa/media theo policy.
Đánh giá tự nhiên/phát âm phải có bộ mẫu người dùng nghe đối chiếu; chưa chọn model
TTS thắng cuộc trong thiết kế này.

## 5. Kết nối domain/API key trong Settings — quyết định cập nhật

Gemini được triển khai trước qua endpoint/API key do người dùng cấu hình. OpenAI/GPT
sau này dùng cùng connection contract. Không cần Codex App Server, Gemini CLI,
OAuth hay login tài khoản để thực hiện phương án API này.

Settings → AI Connections:

- Tên connection, provider/model family.
- Base URL đầy đủ gồm base path/version gateway yêu cầu.
- Protocol: Gemini native hoặc OpenAI-compatible Chat Completions; Responses thêm
  khi endpoint mục tiêu cần, không giả định các wire format giống nhau.
- API key write-only lưu OS keychain; model ID, timeout và giới hạn sử dụng.
- Nút Kiểm tra kết nối; trạng thái và capability theo connection/model/protocol.

Tên model không quyết định protocol. Gemini có API native và lớp OpenAI compatibility
chính thức; domain người dùng có thể là proxy chỉ hỗ trợ một tập con. Cần biết base
URL, model và protocol trước khi gọi. Nếu gateway không list models, nhập model ID
và probe trực tiếp; không bắt người dùng có OAuth/account identity.

Luồng gọi: React Settings lưu non-secret config → Python engine đọc key từ keychain
→ API adapter gọi configured endpoint → model trả tool calls → engine kiểm scope và
thực thi → gửi kết quả lại → model tiếp tục kiểm tra và tự sửa. Key không được trả
lại frontend, ghi vào DB/log/prompt hoặc chuyển sang host khác qua redirect.

Config có revision; run pin endpoint/model/protocol để không âm thầm đổi giữa chừng.
Remote mặc định HTTPS; HTTP localhost chỉ khi cấu hình local rõ ràng. Chỉ adapter AI
mới cho phép custom endpoint theo contract; không tự nới rule của legacy providers.

Probe phải kiểm riêng text, tool round trip, image/audio/video payload, continuation
fields và usage/quota. Chat trả lời được không chứng minh tools/media chạy được.
Chưa có domain/key/model thật nên chưa xác minh gateway cụ thể. API dùng quota và
cách tính phí của endpoint; không suy từ gói ChatGPT/Gemini consumer.

Settings → AI Workflow chọn connection/model cho điều phối và kiểm media. TTS và
reference vẫn chọn riêng. Thiếu audio input thì báo capability thiếu, dùng human
review hoặc connection khác đã cấu hình, không tự đánh dấu đã nghe.

## 6. MCP và skill trong phương án API

Một bộ application tools dùng chung được gọi qua direct API function calling.
Model chọn tool và tham số; coordinator kiểm scope/revision/budget rồi dispatcher
thực thi trong engine. Bản đầu không cần MCP server hoặc cài skill bên ngoài.

Workflow/prompt có version hướng dẫn đọc ngữ cảnh → thao tác → kiểm chứng → sửa lại.
MCP adapter chỉ là phần mở rộng sau này nếu external agent cần điều khiển cùng bộ
tools. CAS, giới hạn, quality gates và provenance vẫn do code thực thi.

## 7. Thứ tự và điều kiện ra bản

1. Pilot Gemini qua base URL/API key người dùng cấp; xác định protocol/model,
   tool round trip và media capabilities. OpenAI/GPT thêm sau qua cùng contract.
2. Thêm revision/run/speech data và tool service cho direct API; dùng fake agent kiểm invariants.
3. Thêm coordinator bền vững; nối vertical slice sửa lời đọc → TTS → QA → tự sửa
   trên clip ngắn, user nghe A/B. Audio-review thiếu phải được khai báo rõ.
4. Mở rộng AI đọc/sửa extraction và dịch theo cảnh, sau đó preview/final QA.
5. Hoàn thiện Settings, tiến độ/diff/rollback, thêm provider đã qua pilot và đóng gói.

Rollout opt-in theo video; giữ manual/legacy để so sánh và tiếp tục project cũ.
Chỉ chuyển AI thành mặc định khi có bằng chứng chất lượng và recovery trên dữ liệu thật.
Đây là thay đổi lớn gồm runtime auth, data, orchestration, tools, media QA và UI;
chưa đủ dữ liệu để đưa ước lượng ngày công đáng tin trước pilot kết nối.

## 8. Nguồn chính thức

- [Gemini OpenAI compatibility](https://aistudio.google.com/docs/openai)
- [Gemini function calling](https://aistudio.google.com/docs/function-calling)

Các nguồn login dưới đây là khảo sát ban đầu, được hoãn theo quyết định dùng API:

- [Codex App Server: tích hợp sản phẩm, auth, model list và tools](https://learn.chatgpt.com/docs/app-server)
- [Codex authentication: subscription và API billing](https://learn.chatgpt.com/docs/auth)
- [Gemini CLI authentication](https://geminicli.com/docs/get-started/authentication/)
- [Gemini CLI ACP và MCP](https://geminicli.com/docs/cli/acp-mode/)
- [Gemini CLI installation](https://geminicli.com/docs/get-started/installation/)
- [Gemini CLI terms/privacy](https://geminicli.com/docs/resources/tos-privacy/)
- [Gemini API OAuth desktop quickstart](https://aistudio.google.com/docs/oauth)
- [Claude Platform OAuth overview, beta](https://platform.claude.com/docs/en/manage-claude/oauth-apps/overview)
- [Claude sign-in: identity không cấp inference/billing](https://platform.claude.com/docs/en/manage-claude/oauth-apps/sign-in-with-claude)
- [Claude linked billing: eligibility và endpoint limits](https://platform.claude.com/docs/en/manage-claude/oauth-apps/linked-billing)

Kế hoạch triển khai chi tiết: [2026-12-18-ai-directed-frameflow.md](superpowers/plans/2026-12-18-ai-directed-frameflow.md).
