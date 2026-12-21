# AI-directed FrameFlow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Chuyển FrameFlow sang AI trực tiếp hiểu, tạo, kiểm tra và sửa nội dung, với kết nối base URL/API key từ Settings, Gemini trước và OpenAI/GPT sau và khả năng tiếp tục/rollback.

**Architecture:** Giữ Python media engine, job queue, artifact và render snapshots. Thêm durable AI coordinator, application tools dùng chung, direct API adapters cho Gemini native/OpenAI-compatible. Dữ liệu lời đọc tách khỏi subtitle; mọi mutation và quality report gắn revision.

**Tech Stack:** Python 3.12, FastAPI/Pydantic, SQLite, React 19/TypeScript/Zustand, Tauri 2, FFmpeg; Gemini custom endpoint được pilot trước, OpenAI/GPT sau dùng chung contract. Chưa chọn version thư viện/runtime mới trước khi thử compatibility.

**Spec:** [AI-directed FrameFlow design](../../2026-12-18-ai-directed-frameflow-design.md).

## Global Constraints

- Đây là kế hoạch để review; chưa được thực thi. Yêu cầu hiện tại: “Chưa code vội”.
- Không ghi đè thay đổi worktree có sẵn hoặc thao tác dữ liệu project thật trong pilot/test.
- Giữ manual/legacy hoạt động; AI mode bật theo video.
- Login không đồng nghĩa với quyền inference, audio/video input, TTS hoặc quota miễn phí.
- Mỗi AI edit phải có actor/base revision/evidence; source, dịch, spoken text và audio có lịch sử.
- Tự sửa tối đa 3 vòng/issue và 20 vòng agent/tool/cảnh trước checkpoint review; budget/thời gian do workflow xác định trước run.
- Không chuyển từ subscription/local sang API tính phí hoặc provider khác ngoài policy đã chọn.
- ASR đúng chữ không chứng minh phát âm/tự nhiên; thiếu audio capability không được báo đã nghe.
- API key write-only lưu OS keychain; chỉ engine gọi endpoint. OAuth/CLI/MCP ngoài phạm vi bản đầu.
- Coordinator không chiếm media worker để chờ child job.
- Các đường dẫn “Create” dưới đây là đề xuất mới; đọc lại file hiện tại và migration sequence trước khi thực hiện.

## Review Focus

1. Người dùng sửa/khóa đoạn khi AI đang suy luận: bản cũ không được ghi đè; candidate vẫn được lưu để đối chiếu. Task 3/5.
2. Timeout sau request trả phí hoặc process chết sau tool mutation: không tự gọi lại gây phí/ghi trùng; giữ trạng thái outcome unknown. Task 2/5.
3. Model có nhận ảnh nhưng không nhận audio: không nâng khả năng trên UI hoặc vượt gate nghe giọng. Task 1/7/9.
4. Split/merge subtitle làm utterance ánh xạ nhiều đoạn: invalidate đúng speech/audio/QA và không thay đổi subtitle hiển thị ngoài changeset. Task 3/6.
5. Xóa key/đổi connection hoặc mở hai app trong lúc run: pause rõ ràng, chỉ một coordinator sở hữu run, không ảnh hưởng CLI cá nhân. Task 2/5/10.

## Cách đọc kế hoạch

Chia thành ba mốc có thể nghiệm thu: A = connection API usable (Task 1–2),
B = lát cắt tự sửa voice (Task 3–7), C = toàn luồng AI và giao diện cuối (Task 8–10).
Chưa triển khai đồng loạt các provider; hoàn thành Gemini custom endpoint pilot trước và dùng cùng
contract cho OpenAI/GPT sau. OAuth và external-agent MCP được hoãn.
Mỗi task kết thúc bằng review deliverable, test liên quan và commit riêng các file
của task khi bước triển khai được cho phép; không gom thay đổi cũ của worktree.

## Task 1: Pilot Gemini custom endpoint và direct API contract

**Files:**
- Create: `docs/experiments/ai-api-connection-pilot.md`
- Create: `tests/engine/ai/test_runtime_contract.py`
- Create: `engine/frameflow/ai/contracts.py`
- Create: `engine/frameflow/ai/runtimes/gemini_api.py`, `openai_compatible.py` và package `__init__.py`.

**Interfaces:**
- `AIConnectionConfig`: ID/label/provider/base_url/protocol/model/timeout/config revision/key_ref; không chứa secret.
- Protocol: `gemini_native|openai_chat_completions`; `openai_responses` thêm khi endpoint mục tiêu yêu cầu.
- `ConnectionStatus`: `unconfigured|checking|ready|invalid_credentials|unreachable|quota_limited|unsupported` và sanitized detail.
- `RuntimeCapabilities`: text/tools/image/audio/video/model listing, mỗi giá trị supported/unsupported/unverified với tested model/protocol/evidence.
- `AgentEvent`: text summary/tool call/usage/quota/completed/error; không lưu hidden reasoning.
- `ToolResult`: status `ok|waiting_job|conflict|unsupported|error`, artifact refs, optional job ID/applied revision/issue refs và sanitized error.
- `ModelChoice`: ID/label/capabilities. `RuntimeSession`/`TurnContext`: versioned messages, tool schema, call IDs và provider continuation fields; không yêu cầu persistent remote session.
- `APIRuntime.probe(config: AIConnectionConfig) -> ConnectionProbe`.
- `APIRuntime.list_models(config: AIConnectionConfig) -> list[ModelChoice]`: optional; thiếu endpoint này vẫn nhập model ID được.
- `APIRuntime.start_turn(session: RuntimeSession, context: TurnContext) -> AsyncIterator[AgentEvent]`.
- `APIRuntime.submit_tool_result(call_id: str, result: ToolResult) -> None`; `cancel(session: RuntimeSession) -> None`.

- [ ] Fake HTTP tests cho base path/version, auth header theo protocol, key redaction, 401/429/timeout/model missing và response lỗi.
- [ ] Implement Gemini native và OpenAI-compatible adapters với normalized event/tool contract; chọn protocol gateway hỗ trợ, không đoán từ tên model/host.
- [ ] Khi có endpoint/key/model, pilot text → tool round trip hai lượt → image → audio → cancel/retry. Lưu capability cụ thể; chưa có credential thì real probe để pending.
- [ ] Kiểm tool IDs/continuation fields, structured output, streaming, context/payload limit và usage. Không cam kết audio/video từ official API nếu custom gateway chưa chứng minh.
- [ ] Chặn redirect gửi key sang host khác; chỉ gọi configured endpoint. Không cài CLI/Node hay dùng token tài khoản consumer.
- [ ] Ghi go/no-go Gemini endpoint: text/tools/image cho lát cắt đầu; thiếu audio cần human review/connection đã cấu hình khác.
- [ ] Run: `rtk uv run pytest tests/engine/ai/test_runtime_contract.py -q`; kỳ vọng pass; real API probe được báo riêng.

## Task 2: AI Connections bằng base URL/API key trong Settings

**Files:**
- Create: `engine/frameflow/ai/connections.py`, `runtime_manager.py`
- Create: `engine/frameflow/db/repositories/ai_connections.py`
- Create: `engine/frameflow/db/migrations/0011_ai_connections.sql` (recheck migration sequence)
- Create: `engine/frameflow/api/routes/ai_connections.py`, `engine/frameflow/api/schemas/ai.py`
- Create: `apps/desktop/src/features/settings/AIConnectionsSection.tsx`, `ai-api.ts`
- Modify: `engine/frameflow/api/app.py`, `api/context.py`, `logging/redaction.py`
- Modify: `apps/desktop/src/features/settings/SettingsPage.tsx`, `apps/desktop/src/lib/api/types.ts`
- Regenerate: `apps/desktop/src/lib/api/openapi.json`, `schema.d.ts`
- Test: `tests/engine/ai/test_connections_api.py`, `tests/ui/features/settings/ai-connections.test.tsx`

**Interfaces:**
- `GET/POST /settings/ai-connections`: sanitized list/create config.
- `PUT /settings/ai-connections/{id}`: update với expected config revision.
- `PUT/DELETE /settings/ai-connections/{id}/credential`: KeyStore write/delete, response chỉ key_present.
- `POST .../{id}/probe`; `GET .../{id}/models`; `DELETE .../{id}` chỉ khi connection không còn được run tham chiếu.
- `RuntimeManager.acquire(connection_id: str, config_revision: int) -> APIRuntime` quản lý HTTP clients/timeouts/cancellation.

- [ ] Test lưu URL/model/protocol, config CAS, key write-only, delete referenced connection; response/log không có secret.
- [ ] Config vào SQLite, key vào OS keychain. Remote mặc định HTTPS; HTTP localhost cần cấu hình local rõ. Không nới policy legacy adapters.
- [ ] UI Gemini trước: tên, base URL, protocol, model ID, API key, timeout/limits, Kiểm tra kết nối/Lưu/Xóa key. Model nhập tay khi gateway không list được.
- [ ] Test unauthorized/quota/timeout/base URL có path/model thiếu; text thành công không tự bật tools/audio.
- [ ] Config/key đổi không âm thầm chuyển host/model giữa run; invalid credentials đưa waiting_auth, giữ checkpoint để resume sau cấu hình lại.
- [ ] Không thêm OAuth/login browser/native auth callback vào bản đầu. OpenAI/GPT sau dùng cùng form và protocol adapters.
- [ ] Regenerate OpenAPI types bằng `api:types`; chạy `rtk uv run pytest tests/engine/ai/test_connections_api.py -q`, `rtk pnpm --dir apps/desktop exec vitest run ../../tests/ui/features/settings/ai-connections.test.tsx`, `rtk pnpm --dir apps/desktop typecheck`.

## Task 3: Revision, scene context và speech plan

**Files:**
- Create: `engine/frameflow/ai/content.py`, `engine/frameflow/ai/speech.py`
- Create: `engine/frameflow/db/repositories/ai_content.py`, `ai_runs.py`
- Create: `engine/frameflow/db/migrations/0012_ai_content_runs.sql` (recheck sequence)
- Modify: `engine/frameflow/domain/segment.py`, `engine/frameflow/services/editor/commands.py`
- Modify: `engine/frameflow/services/editor/save.py`, `invalidation.py`
- Test: `tests/engine/ai/test_content_revisions.py`, `test_speech_plan.py`
- Regression: `tests/engine/editor/test_editor_save.py`, `test_editor_invalidation.py`

**Interfaces:**
- `ChangeSet`: actor, source_id, base_editor_revision, base_extraction_id, command_id, changes, evidence_ids, reason; actor `user|ai|system`.
- `apply_changes(db, project, change_set: ChangeSet) -> AppliedRevision`: dùng chung transaction/CAS, trả new revision và affected dependencies.
- `SpeechPlan`: revision, context hash, utterances; `Utterance`: ID, source segment IDs, spoken_text, time window, voice/reference settings, locked flag.
- `save_speech_plan(db, project, source_id, expected_revision, plan: SpeechPlan) -> AppliedRevision`.
- `SceneContext`: scene time window, summary/glossary/facts, evidence IDs, version/hash.
- Run/step schema có state như spec; `AIWorkflowSnapshot` pin connection/model/TTS/prompt/tool versions, repair limits và budget. Thêm unique mutation command ID theo source.

- [ ] Test migration với DB legacy chứa subtitle/audio/render: hàng cũ được giữ, chưa đánh dấu QA pass; legacy projection 1:1 vẫn đọc được.
- [ ] Test AI edit không đặt `user_edited_at`; user lock/concurrent base revision cũ bị conflict; lặp command ID trả cùng AppliedRevision.
- [ ] Tách reusable transaction core khỏi `save_editor_draft` thay vì bắt AI gửi full render spec để sửa một chữ; giữ contract cũ làm wrapper actor user.
- [ ] Lưu before/after changeset và lineage split/merge; rollback tạo revision mới, không quay lùi version number.
- [ ] Test nhiều subtitle → một utterance và một subtitle → nhiều utterance, không duplicate voice timeline; timeline windows phải hợp lệ trong video.
- [ ] Invalidate từ source/context/spoken_text/reference tới đúng utterance/audio/QA/render. Thay spoken_text không tự sửa subtitle display; đổi tên trong context làm đúng cảnh phụ thuộc stale.
- [ ] Run: `rtk uv run pytest tests/engine/ai/test_content_revisions.py tests/engine/ai/test_speech_plan.py tests/engine/editor -q`.

## Task 4: Application tools cho direct API function calling

**Files:**
- Create: `engine/frameflow/ai/tools/contracts.py`, `registry.py`, `read.py`, `edit.py`, `media.py`, `quality.py`
- Create: package `engine/frameflow/ai/tools/__init__.py`
- Modify: `engine/frameflow/media/localization/requests.py` nếu cần tách shared request service khỏi HTTP schemas
- Test: `tests/engine/ai/test_tools_scope.py`, `test_tools_idempotency.py`, `test_function_call_contract.py`

**Interfaces:**
- `ToolContext`: run/step/connection/project/source IDs, policy snapshot, cancellation, deadline.
- `dispatch_tool(ctx: ToolContext, name: str, arguments: dict) -> ToolResult`.
- ToolResult gồm status, artifact refs, optional job ID, applied revision, issue refs và sanitized error; dùng cùng contract cho Gemini/OpenAI-compatible adapters.
- Read tools trả metadata và media content/resource theo capability runtime, không giả định model truy cập localhost.
- Mutation cần expected revision + command ID; media enqueue dùng durable operation key.

- [ ] Test cross-project/source access bị từ chối; raw path ngoài project, payload quá lớn và tool không allowlist bị từ chối.
- [ ] Implement tool tối thiểu theo bảng spec, reuse editor changesets/localization requests và media helpers; chưa nối các semantic handler chưa triển khai thì trả unsupported rõ.
- [ ] Chuyển tool schema sang protocol function calling; dispatch theo scope/revision rồi trả result đúng call IDs. Không cấp SQL/shell tùy ý; MCP adapter hoãn sau MVP.
- [ ] Test duplicate synthesize request tạo một child job; kết quả completed được đọc lại khi call lặp; changeset conflict được trả structured để agent re-read.
- [ ] Test tool error/content chứa chỉ dẫn không thay đổi policy hay allowlist; credentials không lọt vào tool result.
- [ ] Run: `rtk uv run pytest tests/engine/ai/test_tools_scope.py tests/engine/ai/test_tools_idempotency.py tests/engine/ai/test_function_call_contract.py -q`.

## Task 5: Coordinator có checkpoint, resume và giới hạn

**Files:**
- Create: `engine/frameflow/ai/coordinator.py`, `runner.py`, `policy.py`, `ledger.py`
- Modify: `engine/frameflow/db/repositories/ai_runs.py`, `engine/frameflow/api/app.py`, `api/context.py`
- Create: `engine/frameflow/api/routes/ai_runs.py`
- Modify: `engine/frameflow/jobs/events.py`, `engine/frameflow/jobs/recovery.py`
- Modify: `engine/frameflow/jobs/chains.py`, `engine/frameflow/services/source_start.py` cho opt-in AI start
- Test: `tests/engine/ai/test_coordinator.py`, `test_run_recovery.py`, `test_run_budget.py`

**Interfaces:**
- `start_run(project, source_id, expected_revision, workflow_id) -> AIRun`.
- `advance_run(run_id: str) -> AdvanceResult`: một coordinator step hữu hạn; có waiting_job thì trả ngay.
- `resume_run(run_id: str) -> AIRun`; `cancel_run(run_id: str) -> AIRun`.
- `GET /sources/{id}/ai-runs`, `POST /sources/{id}/ai-runs`, `GET /ai-runs/{id}`, `POST /ai-runs/{id}/resume`, `POST /ai-runs/{id}/cancel`.
- AIRun có lease owner/expiry, checkpoint, run revision, linked child job IDs và usage: measured/estimated/unknown.

- [ ] Fake-agent test: AI đề nghị sửa text → enqueue voice → waiting_job → media hoàn tất → agent đọc report → sửa → chỉ chạy lại affected utterance.
- [ ] Run coordinator với lifecycle riêng, DB lease/transaction ngắn và polling DB bù event loss; chỉ media queue chạy OCR/TTS/render. Child jobs có `next_job_id=None`.
- [ ] Test một media worker vẫn chạy child job được; duplicate event/two coordinators không tạo hai mutation/job; restart tiếp tục đúng pending step.
- [ ] Tách infrastructure retry của cùng frozen request khỏi semantic repair cần request/revision mới. Outcome unknown của call đã gửi phải chờ reconcile; không tự retry hoặc báo chưa tốn phí.
- [ ] Enforce 3 repair rounds/issue, 20 agent/tool turns/cảnh, user budget/deadline; không có progress thì dừng review, không lặp prompt vô hạn.
- [ ] Auth/quota/connection change chuyển waiting_auth/waiting_quota, không tự fallback provider trả phí. Cancel chặn attach kết quả cũ; giữ cache/report để resume nếu còn hợp lệ.
- [ ] Run: `rtk uv run pytest tests/engine/ai/test_coordinator.py tests/engine/ai/test_run_recovery.py tests/engine/ai/test_run_budget.py tests/engine/test_jobs_service.py -q`.

## Task 6: TTS theo utterance và ứng viên audio

**Files:**
- Create: `engine/frameflow/media/localization/utterance_tts.py`, `utterance_track.py`
- Create: `engine/frameflow/db/repositories/utterance_audio.py`
- Create: `engine/frameflow/db/migrations/0013_utterance_audio_quality.sql` (recheck sequence; Task 7 dùng phần quality)
- Modify: `engine/frameflow/media/localization/tts_handler.py`, `fitting.py`, `voice_deps.py`
- Modify: `engine/frameflow/domain/voice_track.py`
- Test: `tests/engine/ai/test_utterance_tts.py`, `test_utterance_dependencies.py`
- Regression: `tests/engine/localization/test_tts_handler.py`, `test_local_shortening.py`, `test_tts_resume.py`

**Interfaces:**
- `synthesize_utterances(ctx, speech_plan_revision, utterance_ids, operation_key) -> JobRef`.
- `AudioCandidate`: utterance ID/revision, spoken text hash, model/reference/options, raw/fitted artifact refs, timing/fit metadata, status.
- `select_candidate(ctx, utterance_id, candidate_id, expected_revision) -> AppliedRevision`.
- Raw cache key gồm spoken text + TTS/reference/config identity; fit key thêm utterance timing. Track dependency gồm ordered selected candidate IDs và speech plan revision.

- [ ] Test 1:1 legacy path giữ hành vi/cache; AI path đọc spoken_text, không ghi ngược `translated_text`.
- [ ] Trích reusable raw synthesis/fit/attach primitives từ `_TtsJob` trước khi dùng ở utterance path; reuse resource lease, cancellation và provider ledger hiện tại.
- [ ] Lưu AudioCandidate riêng vì voice artifact hiện tại gắn segment không biểu diễn được quan hệ nhiều-nhiều; selected utterance track không giả làm nhiều segment voice trùng audio.
- [ ] Trong AI mode tắt semantic auto-shorten của handler cũ; overflow là issue để coordinator quyết định sửa speech plan. Fitting kỹ thuật vẫn chạy trong policy.
- [ ] Test split/merge, đổi reference, sửa một utterance: chỉ phần phụ thuộc stale; failed candidate không thay thế selected candidate đang hợp lệ; attach CAS reject result cũ.
- [ ] Assemble track theo utterance timeline, không lặp audio cho từng subtitle; cache/restart dùng lại raw candidates đã hoàn thành.
- [ ] Run: `rtk uv run pytest tests/engine/ai/test_utterance_tts.py tests/engine/ai/test_utterance_dependencies.py tests/engine/localization/test_tts_handler.py tests/engine/localization/test_local_shortening.py tests/engine/localization/test_tts_resume.py -q`; kỳ vọng pass. Chỉ chạy real TTS trên project sao chép sau khi fake tests pass.

## Task 7: Audio QA và vòng tự sửa voice có bằng chứng

**Files:**
- Create: `engine/frameflow/ai/quality.py`
- Create: `engine/frameflow/db/repositories/ai_quality.py`
- Create: `engine/frameflow/media/quality/audio.py`, `transcript.py`
- Create: `engine/frameflow/ai/workflows/voice.py`, `prompts/voice-repair-v1.md`
- Create: `engine/frameflow/media/quality/__init__.py`, `engine/frameflow/ai/workflows/__init__.py`
- Modify: `engine/frameflow/ai/tools/quality.py`, `engine/frameflow/ai/coordinator.py`
- Test: `tests/engine/ai/test_audio_quality.py`, `test_voice_repair_workflow.py`
- Create: `docs/experiments/ai-voice-repair-pilot.md`

**Interfaces:**
- `QualityReport`: evaluated revision/artifact hashes, coverage, detector versions, checks, issues và outcome `pass|fail|incomplete`.
- `QualityIssue`: ID/type/severity/evidence/repair count/status; thiếu audio review là incomplete, không auto pass.
- `analyze_audio(candidate_id: str) -> QualityReport`; `compare_transcript(candidate_id, expected_spoken_text) -> QualityReport`.
- `review_audio(ctx, candidate_id) -> QualityReport`: chỉ provider được verified audio capability mới nhận task nghe; không có thì issue cần người dùng nghe.

- [ ] Fixture tests cho file hỏng, clipping/silence, text bị thiếu số, timing overflow; report chỉ nêu mức bằng chứng detector thực sự có.
- [ ] Reuse ASR backend sau khi xác minh ngôn ngữ tiếng Việt, resampling và cancellation; adapter ASR hiện có cho extraction không tự chứng minh phù hợp QA voice.
- [ ] Wire voice workflow: AI đọc issue → sửa cách nói/ngắt hoặc chia utterance → synthesize → review lại; repair không đổi ý/tên/số và không vượt timing policy.
- [ ] Test ASR khớp nhưng thiếu audio capability vẫn incomplete; model chỉ trả lời “đã nghe” không có media delivery evidence bị từ chối report đó.
- [ ] Test hard limit, no-improvement, locked text, hallucinated issue ID và report cho revision cũ; giữ candidate tốt trước đó để review.
- [ ] Pilot clip 20–30 giây gồm câu dài, số/tên riêng, câu gốc chia nhiều cue; nghe A/B với người dùng. Ghi latency, số repair, token/quota được báo, inference time và unresolved issues. Không kết luận giọng tự nhiên chỉ từ ASR.
- [ ] Run: `rtk uv run pytest tests/engine/ai/test_audio_quality.py tests/engine/ai/test_voice_repair_workflow.py -q`; báo riêng owner-listening còn pending nếu chưa có.

## Task 8: AI đọc/sửa extraction và dịch theo cảnh

**Files:**
- Create: `engine/frameflow/ai/workflows/extract.py`, `translate.py`
- Create: `engine/frameflow/ai/prompts/extract-v1.md`, `translate-v1.md`
- Create: `engine/frameflow/media/extraction/evidence.py`
- Modify: `engine/frameflow/media/extraction/handler.py`, `document.py`, `ocr.py`, `hybrid.py`
- Modify: `engine/frameflow/media/localization/translate_handler.py`, `translation.py`
- Modify: `engine/frameflow/ai/tools/read.py`, `edit.py`, `media.py`
- Test: `tests/engine/ai/test_ai_extraction.py`, `test_scene_translation.py`
- Regression: `tests/engine/test_extraction_ocr.py`, `tests/engine/localization/test_translation_core.py`

**Interfaces:**
- `FrameEvidence`: sample timestamp, image artifact, regions/recognition candidates, source hash.
- `ExtractProposal`: segment operations + evidence IDs + unresolved ambiguities; applies qua ChangeSet, không direct DB write.
- `TranslationProposal`: scene context revision, segment mapping, subtitle text, separate SpeechPlan proposal, names/numbers evidence.
- `build_scene_context(source_id, scene_window, revision) -> SceneContext`; cảnh được AI đề xuất theo dữ liệu, không áp cố định một câu = một cue.

- [ ] Fixture frame có subtitle di chuyển, nhiều vùng chữ/nhãn màn hình, chữ mờ và OCR/ASR bất đồng; AI yêu cầu frame khác và sửa source có evidence.
- [ ] Giữ full-frame geometry-aware detection hiện tại; OCR/ASR là draft/evidence tùy nhu cầu, AI có thể đọc frame trực tiếp, không bắt mọi sửa phải qua OCR cũ.
- [ ] AI resolve conflict với evidence; không thấy rõ giữ uncertainty/request review thay vì bịa source. Promote theo extraction/revision guards, không ghi đè user edits.
- [ ] Dịch toàn cảnh với context/glossary, kiểm tên/số/ý nghĩa; chunk theo budget nhưng context scene được pin/hash, vượt hai cue lân cận hiện tại.
- [ ] Test câu bị chia thành nhiều cue vẫn giữ ngữ nghĩa, sửa tên ở scene context làm affected translations stale; unchanged scenes không bị rerun.
- [ ] Run: `rtk uv run pytest tests/engine/ai/test_ai_extraction.py tests/engine/ai/test_scene_translation.py tests/engine/test_extraction_ocr.py tests/engine/localization/test_translation_core.py -q`; kỳ vọng pass. Pilot media thật gồm trường hợp OCR lỗi đã từng gặp, ghi before/after và người dùng đánh giá bản dịch.

## Task 9: Preview, final QA và gates theo revision

**Files:**
- Create: `engine/frameflow/ai/workflows/render.py`, `prompts/render-review-v1.md`
- Create: `engine/frameflow/media/quality/video.py`
- Modify: `engine/frameflow/services/render.py`, `engine/frameflow/ai/tools/quality.py`
- Modify: `engine/frameflow/ai/tools/media.py`, `engine/frameflow/ai/coordinator.py`
- Test: `tests/engine/ai/test_render_quality_gate.py`, `test_final_review.py`
- Regression: `tests/engine/test_render_snapshot.py`, `test_render_execute.py`

**Interfaces:**
- `check_ai_render_readiness(source_id, content_revision, speech_revision) -> QualityReport`.
- Preview có thể chạy khi còn issue để lấy bằng chứng; final export có gate chặt theo workflow và revision, không dùng QA pass của bản cũ.
- `inspect_preview(ctx, preview_artifact_id) -> QualityReport`: frame/audio sampling coverage được lưu cùng issue locations.

- [ ] Test final blocked nếu source uncertainty, audio review incomplete theo policy hoặc report revision cũ; preview vẫn chạy trong scope cho phép.
- [ ] Pin selected utterance track/candidates và QA IDs vào AI render snapshot; giữ legacy snapshot input compatibility.
- [ ] AI xem frame preview, subtitle coverage/layout/logo và audio/timing nếu connection hỗ trợ; sửa render spec trong setup của user rồi tạo preview lại.
- [ ] Kiểm kỹ thuật toàn file: decode/duration/stream integrity và timeline coverage; semantic review theo mẫu không được báo đã xem mọi frame.
- [ ] Khi final render xong chạy final QC; output có issue thì giữ artifact ứng viên, chưa completed/export-ready. User waiver có actor/reason/revision, không giả detector pass.
- [ ] Run: `rtk uv run pytest tests/engine/ai/test_render_quality_gate.py tests/engine/ai/test_final_review.py tests/engine/test_render_snapshot.py tests/engine/test_render_execute.py -q`.

## Task 10: Workflow Settings, quan sát, rollback và đóng gói

**Files:**
- Create: `apps/desktop/src/features/settings/AIWorkflowSection.tsx`
- Create: `apps/desktop/src/features/ai/AIRunPanel.tsx`, `AIChangeReview.tsx`, `api.ts`
- Modify: `apps/desktop/src/features/settings/SettingsPage.tsx`
- Modify: `apps/desktop/src/features/sources/PipelineStartDialog.tsx`, `BatchSources.tsx`
- Modify: `apps/desktop/src/features/editor/EditorPage.tsx`, `AudioInspector.tsx`
- Modify: `apps/desktop/src/features/jobs/sync-engine.ts`, `sync-store.ts`
- Modify: `engine/frameflow/api/schemas/ai.py`, `engine/frameflow/api/routes/ai_runs.py`
- Modify: `apps/desktop/src-tauri/src/runtime_manifest.rs`, `sidecar.rs` và packaging script được xác định trong pilot
- Regenerate: `apps/desktop/src/lib/api/openapi.json`, `schema.d.ts`, update `types.ts`
- Test: `tests/ui/features/settings/ai-workflow.test.tsx`, `tests/ui/features/ai/ai-run.test.tsx`, `tests/packaging/test_ai_runtime.py`
- Create: `docs/experiments/ai-directed-frameflow-acceptance.md`

**Interfaces:**
- Workflow Settings lưu connection/model từng vai trò, TTS/reference tách riêng, upload/repair/budget policy; source run pin snapshot, không đọc config đổi giữa chừng.
- RunPanel hiển thị bước, đang đợi gì, issue/sửa gì, repair count, child job và quota/usage có nhãn unknown nếu không đo được.
- ChangeReview hiển thị source/subtitle/spoken text diff, evidence, audio A/B, giữ/sửa/khóa/revert tạo revision mới; không lộ hidden reasoning.

- [ ] Test workflow thiếu image/audio capability hiển thị chức năng thiếu trước run; API connection chính không tự làm TTS/reference sẵn sàng.
- [ ] Thêm Start with AI, pause/cancel/resume và chờ quota/auth. UI không yêu cầu user duyệt từng sửa hợp lệ trong policy.
- [ ] Test navigation/remount/app restart khôi phục run, missing WebSocket event vẫn polling DB; unsaved editor draft được bảo vệ khi AI có revision mới.
- [ ] Test rollback/diff, locked segment và final gate chưa đạt; progress không ghi completed chỉ vì child TTS completed.
- [ ] Pin HTTP/SDK dependencies và protocol contract đã thử; build Python runtime chứa đúng dependencies, không thêm Codex/Gemini CLI hay Node để gọi API.
- [ ] API key vào OS keychain; ship app không kèm credential máy build. Test mở hai app/worker owner mất/kill child để không sinh double-run hoặc process mồ côi.
- [ ] Run: `rtk uv run pytest tests/engine/ai tests/engine/editor tests/engine/localization tests/engine/test_render_snapshot.py tests/engine/test_render_execute.py tests/packaging/test_ai_runtime.py -q`; kỳ vọng pass. Run UI: `rtk pnpm --dir apps/desktop exec vitest run ../../tests/ui/features/settings ../../tests/ui/features/ai ../../tests/ui/features/jobs/sync-engine.test.ts`; kỳ vọng pass. Chạy `rtk pnpm --dir apps/desktop typecheck`, scoped ESLint/Ruff cho file đã sửa và regenerate/kiểm OpenAPI types.
- [ ] Native acceptance trên app ký: kết nối API thật, clip ngắn, clip subtitle di chuyển, clip câu dài/tên/số, restart giữa TTS, quota/auth expiration giả lập, final render. Sau đó chạy video dài trên bản sao project; lưu manual vs AI comparison, nghe mẫu người dùng, thời gian/chi phí và vấn đề còn lại.
- [ ] Chỉ đề xuất AI default sau acceptance; bản đầu opt-in. Không publish/replace installed app chỉ vì plan được review; triển khai/phân phối thực hiện theo yêu cầu lúc đó.

## Điểm chốt trước khi triển khai

- Quyết định người dùng: Gemini qua base URL/API key trước; OpenAI/GPT sau dùng cùng connection/tool contract. OAuth/CLI/MCP ngoài MVP.
- Chưa có endpoint/key/model thật nên gateway capability còn chờ Task 1 chứng minh. Không bỏ QA chỉ để dùng duy nhất một endpoint.
- Mốc B phải được nghiệm thu chất lượng trước khi mở rộng toàn bộ video; không đánh giá thành công bằng tỷ lệ job completed.
- Bản kế hoạch này chưa bắt đầu task nào; các checkbox đều để trống đúng yêu cầu chưa code.
