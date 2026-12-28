# AI Recap Studio trong FrameFlow

Ngày: 27/12/2026. Trạng thái: thiết kế đã được duyệt, implementation plan đang được lập.

## 1. Ý định và lý do

FrameFlow cần một luồng tạo video kể chuyện bằng tiếng Việt từ video nguồn Nhật, Hàn, Trung hoặc Việt. Người dùng có thể nhập một video hoặc một danh sách video, để AI phân tích nội dung, viết lời tường thuật ngôi thứ ba, chọn giọng đọc, phối âm thanh, render từng video và ghép thành một video tổng.

Luồng dựng hiện tại (`add link → setup → từng step → editor → render`) phải tiếp tục hoạt động với cùng dữ liệu và hành vi. AI Recap Studio là một workspace mới trong cùng ứng dụng desktop, có domain, route, job kind và artifact namespace riêng. Nó tái sử dụng capability qua adapter ổn định thay vì cho state machine hiện tại biết về recap.

## 2. Giả định MVP

- Giữ nguyên độ dài và diễn biến hình ảnh của từng video; lời kể bám theo timeline cảnh.
- Kịch bản mặc định là tiếng Việt, ngôi thứ ba, giọng kể dạng recap, có mở đầu, diễn biến, chuyển đoạn và kết thúc.
- Người dùng luôn có bước duyệt/sửa kịch bản trước khi tạo narration.
- MVP xử lý batch tuần tự qua một RecapWorker riêng; mỗi video có trạng thái và lỗi riêng.
- Nguồn video chỉ được xử lý khi người dùng có quyền sử dụng; ứng dụng hiển thị nhắc bản quyền ở bước nhập.

## 3. Mục tiêu

- Thêm entry point “AI Recap” trong FrameFlow mà không đổi luồng cũ.
- Nhập file cục bộ, một URL video hoặc nhiều URL/file.
- Nhận diện ngôn ngữ và tạo transcript/scene map.
- Sinh, chỉnh sửa, lưu phiên bản và regenerate kịch bản tiếng Việt.
- Chọn giọng hệ thống/giọng mẫu, tốc độ, cao độ và âm lượng.
- Giữ/tắt tiếng gốc, chỉnh volume gốc, có ducking khi narration phát.
- Tạo preview và render riêng từng video.
- Sắp xếp các clip, nối thành video tổng và xuất MP4.
- Có pause, cancel, retry, resume và progress theo item.
- Giữ nguyên khả năng mở/chạy/render các project hiện tại.

## 4. Không làm trong MVP

- Không tự động chọn và cắt lại cảnh để rút gọn video.
- Không lồng tiếng đối thoại nhân vật theo từng nhân vật.
- Không thay đổi khuôn mặt, phong cách hình ảnh hoặc tạo cảnh mới.
- Không biến recap thành một loại source video của editor cũ.
- Không tự động gửi video/transcript/frame ra ngoài. Provider cloud chỉ chạy sau khi người dùng bật provider và chấp thuận phạm vi dữ liệu.
- Không tự động đăng lên YouTube/TikTok.

## 5. Không được xảy ra

- Route, schema, migration hoặc job handler mới làm thay đổi kết quả của luồng source/editor/render cũ.
- Phiên bản mới làm mất hoặc không mở được project cũ sau migration. Không cam kết mở DB đã nâng schema bằng binary cũ.
- Một video lỗi làm hỏng toàn bộ batch.
- Sửa kịch bản trong lúc job đang chạy làm job ghi đè nhầm audio/render mới.
- Huỷ job để lại file output dở dang được coi là bản hợp lệ.
- Xoá project recap làm mất artifact được tham chiếu bởi project khác.
- Lộ API key hoặc gửi video ra ngoài khi người dùng chưa bật provider cloud.

## 6. Các hướng đã cân nhắc

| Hướng | Mô tả | Đánh đổi |
|---|---|---|
| **A (đã chọn)** | Workspace và bounded context recap riêng trong FrameFlow; adapter dùng lại ingest, ASR, TTS, artifact, worker và FFmpeg. | Cần bảng/API/UI mới, nhưng cô lập tốt và rollback dễ. |
| B | Thêm `workflow_mode=recap` vào source/batch hiện tại. | Ít màn hình mới hơn nhưng làm state machine cũ phức tạp, tăng regression risk. |
| C | Orchestrator recap chạy trong service riêng. | Mở rộng cloud tốt nhưng thêm deployment, IPC, credential và sync artifact. |

## 7. Kiến trúc đề xuất

### 7.1 UI

Thêm route/project child route riêng, ví dụ `/projects/:projectId/recap` và các màn con:

1. **Recap Projects**: danh sách project recap, tạo mới, mở/xoá.
2. **Import**: kéo thả file, nhập URL, paste danh sách URL, hiển thị metadata và lỗi từng dòng.
3. **Understand**: transcript, scene markers, ngôn ngữ nguồn, trạng thái phân tích.
4. **Script**: preview video, timeline scene, editor kịch bản, regenerate theo scene hoặc toàn bài.
5. **Voice & Mix**: chọn giọng, preview, tốc độ/cao độ, narration volume, original volume, mute, ducking.
6. **Render**: danh sách item, preview từng clip, retry/cancel, reorder, nút “Ghép và render”.
7. **Output**: video tổng, từng clip, metadata và mở thư mục.

### 7.2 Domain và storage

Recap project là project con của một FrameFlow project hiện có. UI và API kiểm tra `X-FrameFlow-Project` bằng dependency hiện tại. Tạo bảng riêng và artifact manifest riêng, không tái sử dụng `source_videos` cho workflow recap:

```text
recap_projects
  id, project_id, name, language, status, settings_json, revision, created_at, updated_at

recap_items
  id, recap_project_id, ordinal, source_kind, source_url, source_artifact_id,
  duration_ms, source_language, status, error_code, error_message, revision

recap_understanding
  recap_item_id, transcript_artifact_id, scene_map_json, model_id, config_hash, revision

recap_scripts
  id, recap_item_id, version, language, style, text, scene_segments_json,
  model_id, prompt_hash, status, created_at

recap_narrations
  id, recap_item_id, script_id, voice_id, audio_artifact_id, speed, pitch,
  volume, duration_ms, status, config_hash

recap_renders
  id, recap_item_id, narration_id, mix_config_json, output_artifact_id,
  status, render_snapshot_hash, created_at

recap_timelines
  recap_project_id, version, item_order_json, transition_config_json,
  output_artifact_id, status

recap_artifacts
  id, project_id, recap_project_id, item_id, kind, rel_path, sha256, size_bytes, status

recap_jobs
  id, project_id, recap_project_id, item_id, stage, input_revision, input_hash,
  status, checkpoint_artifact_id, created_at

recap_job_attempts
  id, job_id, attempt_number, status, provider_request_id, result_state,
  started_at, finished_at, error_code
```

Artifact path dùng namespace `recap/<recap_project_id>/items/<item_id>/...`; file tạm chỉ được publish sau khi ffprobe và manifest transaction thành công. Không chia sẻ artifact giữa các FrameFlow project.

### 7.3 API dự kiến

```text
GET    /projects/{project_id}/recap
POST   /projects/{project_id}/recap
GET    /projects/{project_id}/recap/{recap_id}
DELETE /projects/{project_id}/recap/{recap_id}

POST   /projects/{project_id}/recap/{recap_id}/items/import
GET    /projects/{project_id}/recap/{recap_id}/items
DELETE /projects/{project_id}/recap/{recap_id}/items/{item_id}
POST   /projects/{project_id}/recap/{recap_id}/items/{item_id}/understand

GET    /projects/{project_id}/recap/{recap_id}/items/{item_id}/transcript
GET    /projects/{project_id}/recap/{recap_id}/items/{item_id}/scenes
POST   /projects/{project_id}/recap/{recap_id}/items/{item_id}/scripts
PUT    /projects/{project_id}/recap/{recap_id}/scripts/{script_id}
POST   /projects/{project_id}/recap/{recap_id}/scripts/{script_id}/regenerate

GET    /projects/{project_id}/recap/voices
POST   /projects/{project_id}/recap/{recap_id}/items/{item_id}/narration/preview
POST   /projects/{project_id}/recap/{recap_id}/items/{item_id}/narration
PUT    /projects/{project_id}/recap/{recap_id}/items/{item_id}/mix
POST   /projects/{project_id}/recap/{recap_id}/items/{item_id}/render

PUT    /projects/{project_id}/recap/{recap_id}/timeline
POST   /projects/{project_id}/recap/{recap_id}/assemble
GET    /projects/{project_id}/recap/{recap_id}/jobs/{job_id}
POST   /projects/{project_id}/recap/{recap_id}/jobs/{job_id}/cancel
POST   /projects/{project_id}/recap/{recap_id}/jobs/{job_id}/retry
```

API recap dùng response/job type riêng. Adapter nội bộ mới gọi capability hiện có; không mở rộng request schema của source/editor để chứa field recap.

### 7.4 Pipeline và tính nhất quán

Mỗi bước đóng băng input bằng revision/config hash:

```text
import → normalize → detect language → ASR/OCR → scene map
      → script draft → user approval/edit
      → TTS narration → audio mix → clip render
      → timeline order → final assembly
```

Job chỉ được ghi output nếu revision/hash lúc hoàn thành vẫn khớp input đã đóng băng. Recap dùng `recap_jobs` và `RecapWorker` riêng, không mở rộng `Job` hiện tại hoặc bắt handler cũ đọc recap state. Regenerate kịch bản sẽ tạo script version mới và đánh dấu narration/render cũ là stale, không xoá bản cũ ngay. MVP chạy tuần tự nhưng mỗi item giữ progress và lỗi riêng.

### 7.5 AI và provider

- Dùng ASR local nếu model sẵn có; provider cloud chỉ bật khi người dùng cấu hình rõ.
- LLM nhận transcript, scene timestamps, source language và style settings; prompt yêu cầu ngôi thứ ba, không bịa chi tiết không có trong nguồn.
- Kịch bản lưu cả raw text và scene mapping để người dùng kiểm tra câu nào gắn với cảnh nào.
- TTS tái sử dụng voice catalog/provider hiện có qua `NarrationAdapter`.
- Cache theo `(transcript_hash, script_hash, voice_id, voice_config)` để regenerate không tốn lại audio không đổi.

### 7.6 Audio/video

- `original_volume` và `narration_volume` là giá trị độc lập, chuẩn hoá 0–1.
- `original_muted=true` là shortcut cho `original_volume=0`, vẫn giữ cấu hình rõ trong snapshot.
- Mặc định ducking audio gốc khi narration phát; cho phép tắt ducking.
- Mọi clip phải có format/fps/resolution thống nhất trước assembly; nếu khác, normalize ở bước ingest.
- Assembly dùng concat theo timeline đã freeze; transition là tùy chọn sau MVP, mặc định hard cut.

## 8. Tương thích và cô lập luồng cũ

- Không thêm recap field vào `source_videos`, editor JSON hoặc render snapshot schema hiện tại.
- Migration chỉ bổ sung bảng/index recap vào DB hiện tại và không sửa dữ liệu cũ; binary cũ có thể từ chối DB đã nâng schema.
- RecapWorker có queue/dispatcher riêng; handler cũ không đọc job recap.
- UI entry point mới nằm cạnh luồng cũ; không đổi route/label hoặc default state của `VideoSetupRoute`.
- Dùng feature flag `ai_recap_studio` để rollout và tắt toàn bộ entry point nếu cần.
- Regression gate: test route cũ, source setup, localization, snapshot/render và mở project cũ trước khi bật flag.

## 9. Rollout

1. Spike local: một video ngắn, ASR → script → TTS → mix → render.
2. Foundation: schema, artifact namespace, job kinds, API skeleton, feature flag.
3. Single-item vertical slice hoàn chỉnh.
4. Batch import và per-item failure/retry.
5. Script editor/versioning và voice/mix controls.
6. Timeline assembly và final output.
7. Golden media tests, cancellation/recovery tests, backward-compatibility tests.
8. Bật feature flag cho nội bộ, sau đó mới bật mặc định.

## 10. Quyết định còn mở

- Provider LLM mặc định là local hay Gemini/OpenAI khi người dùng đã cấu hình provider?
- Có cần bắt buộc phụ đề/transcript để người dùng duyệt trước khi TTS không?
- Giới hạn MVP cho mỗi video và mỗi batch là bao nhiêu phút/dung lượng?
- Có cần import trực tiếp playlist/channel hay chỉ danh sách URL?
- Output mặc định là 16:9, 9:16 hay cho chọn theo project?

Các quyết định này không thay đổi nguyên tắc cốt lõi: recap chạy trong FrameFlow nhưng tách khỏi source/editor workflow hiện tại.
