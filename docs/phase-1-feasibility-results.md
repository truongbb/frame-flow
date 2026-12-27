# FrameFlow Phase 1 feasibility evidence

Updated: 2026-12-12 (Asia/Ho_Chi_Minh)

This is an evidence ledger, not a production readiness claim. Unrun quality gates remain unverified.

## Mac ARM64 baseline

- Hardware observed earlier: MacBook Pro M1 Pro, 16 GB RAM.
- Python 3.12.13 through uv; Node 24.15.0; Rust/Cargo and Xcode present.
- FFmpeg-full 9.1 includes `ass`, `subtitles`, `drawtext`, `boxblur`, `atempo` and VideoToolbox.
- Disk was approximately 35–37 GiB free during the experiment. Model downloads and media retention must be bounded.
- Synthetic 4-second ASS subtitle + watermark + blur render decoded successfully with libx264 and h264_videotoolbox.

## Windows baseline supplied by user

- Intel i7-10700K, 16 GB RAM, RTX 2060 6 GB, driver 610.88 / CUDA UMD 13.3.
- Python 3.12.4, uv 0.13.14, yt-dlp 2026.12.06.
- FFmpeg has `subtitles`, `ass`, `drawtext`, `boxblur` and `h264_nvenc`.
- Synthetic 1280x720 H.264/AAC 10-second encode with `h264_nvenc` completed in about 1.06 seconds (9.39x); ffprobe duration 10.000 seconds. A separate full-decode check was not supplied for Windows. This does not establish CUDA inference or full-pipeline throughput.

## Source intake

### Bilibili

- User sample `BV1sX14zDEBD` normalized from `/en/video/` to `/video/`.
- yt-dlp 2026.10.26 metadata succeeded without cookies: BiliBili extractor, duration 701.888 seconds, formats through 1080p, no subtitle tracks observed.
- The first 20-second FFmpeg section download failed with HTTP 403. A direct Range probe using the extractor's media URL and returned headers produced HTTP 206/1024 bytes. Diagnosis: this attempt does not prove media is unavailable; URL expiry/header handling and downloader integration need a robust retry path.
- Full file download remains unverified.

### RedNote/Xiaohongshu

- User sample: `http://xhslink.com/o/8bcv3loYQUW`, which redirects through Xiaohongshu/RedNote.
- Unmodified yt-dlp 2026.12.06 reports Unsupported URL for this share alias. The upstream extractor recognizes only the item-page host/path and the redirect can reach a login page.
- An isolated probe at `work/feasibility/rednote/download_rednote.py` adds alias/short-link handling and uses upstream media parsing. It downloaded the public sample without cookies after using the Xiaohongshu site-root Referer for CDN requests.
- Observed result: MP4, H.264 1080x1920 + AAC, duration 308.709002 seconds, 113351493 bytes, SHA-256 `b4ac73d8c76f5502522e762c8a51782358bf70456dd5ff5abb7371d561ab1f31`. Full FFmpeg decode returned 0 in 7.82 seconds.
- Probe self-tests pass. Only one public sample is covered; authenticated/private posts, galleries, batches and Windows download are unverified.

## Mac OCR/ASR probe

Input: RedNote file above, source interval 15–45 seconds, 60 frames at 2 FPS, OCR region x=0..1080, y=1360..1700.

### RapidOCR

- Package: `rapidocr-onnxruntime==1.4.4`, ONNX Runtime CPU.
- Initialization 1.388 seconds; 60-frame inference 16.331 seconds; total 17.72 seconds.
- Process-tree peak RSS approximately 672,530,432 bytes.
- Produced 16 segments and read the main Chinese burned-in captions. It also emitted short false positives (`D`, `G`, `福`) and alternated visually similar characters (`暄`/`喧`).
- Status: ran, quality unverified. No labelled CER/recall reference set yet.
- A sample-specific postprocess filters box centers to crop y=90..185 at confidence >=0.85, then groups contiguous strings of length >=6 with similarity >=0.85. It reduces 16 raw intervals to six dialogue cues; two groups retain variants and needs_review. This heuristic can merge near-but-distinct dialogue and is not validated beyond this sample. Original frames/recognitions remain unchanged.

### MLX Whisper

- Package `mlx-whisper==0.4.3`, cached `mlx-community/whisper-large-v3-turbo`, float16, MLX Metal.
- First inference 9.434 seconds; total elapsed 20.334 seconds for the 30-second WAV.
- MLX peak memory approximately 2,463,001,462 bytes; process-tree peak RSS approximately 580,698,112 bytes (allocator/Metal memory is reported separately).
- Produced 11 source-time segments with Chinese text and timestamps. Status: ran, quality unverified.
- A second run with word timestamps produced refined segment starts (for example the long cue originally spanning source 27.700–35.220 starts at 33.440 with word alignment). Inference including model load/alignment was 11.699 seconds, process total 17.492 seconds, MLX peak 2,496,532,370 bytes. This is a separate process with warmed OS caches, not a steady-state repeated benchmark.
- Concrete OCR/ASR disagreements: OCR reads `杏干馍`, ASR `杏干膜`; OCR reads `暄软麦香`, ASR returns `鲜软` and `内香`. At source 42.5–45 seconds OCR reads `妈吃半个馍` while ASR returns shorter different fragments. Burned-in text is a visual reference, not proof that the spoken words match it. Recognition and timestamp accuracy are not passed.

### Helper checks and review output

- Seven deterministic tests pass for interval merging, blanks, missing-frame gaps, timestamp validation/SRT, and the sample-specific consensus filter retaining variants.
- Generated `ocr-review.mp4` overlays extracted Chinese cues for visual inspection; it is not Vietnamese translation.
- `comparison-ocr-asr.mp4` overlays white OCR and yellow word-aligned ASR on the 30-second source clip with original audio and original burned-in subtitles preserved.
- No paid API, TTS or translation model was used. No canonical plan files were modified. Dependency installation is isolated in `work/feasibility/mac-ocr-asr/.venv`; exact observed versions are in `requirements-observed.txt`.

Artifacts:

- `work/feasibility/mac-ocr-asr/ocr-report.json`
- `work/feasibility/mac-ocr-asr/ocr-source-time.srt`
- `work/feasibility/mac-ocr-asr/asr-report.json`
- `work/feasibility/mac-ocr-asr/asr-source-time.srt`
- `work/feasibility/mac-ocr-asr/asr-word-source-time.srt`
- `work/feasibility/mac-ocr-asr/asr-word-report.json`
- `work/feasibility/mac-ocr-asr/ocr-consensus-source-time.srt`
- `work/feasibility/mac-ocr-asr/comparison-ocr-asr.mp4`
- `work/feasibility/mac-ocr-asr/ocr-frames.json`
- `work/feasibility/rednote/README.md`

## Vietnamese local-voice composition demo (2026-12-12)

- Source: the same RedNote 15–45-second clip. Six Vietnamese translations were prepared by the assistant from OCR captions; this is not an automatic translation-provider benchmark. Food-name and meaning review remain required.
- TTS: installed macOS Linh vi_VN through say, 190 words/minute; six independent AIFF/WAV files. No external API or paid provider used.
- Fitting: atempo capped at 1.2, short sentences followed by silence; first cue borrows approximately 0.56 seconds from the following gap. Actual measured fitted durations do not overlap the next cue. Four timing helper tests pass; overflow paths block rather than trim words.
- Render: VideoToolbox with software fallback disabled, H.264/AAC 1080x1920, 30.000 seconds, full decode exit 0. Fixed blur of Chinese subtitle region, Vietnamese ASS, and text watermark visually checked on an output frame.
- Original Chinese audio/background are muted, not separated. The generated voice waveform is non-silent; naturalness/pronunciation, meaning and perceptual sync have not been listener-graded.
- Artifacts: work/feasibility/mac-vietnamese-demo/frameflow-vi-local-demo.mp4, manifest.json, vi.srt, vi-voice-track.wav and README.md.

## Local reference-voice composition demo (2026-12-12)

- User-supplied MP3 reference: source 8.80–16.35 seconds (7.55 seconds), mono 24 kHz. The automatic reference transcript has not been human-verified. Original audio and model assets remain unchanged.
- Local cached F5-TTS Vietnamese + Vocos, MPS, 32 steps, seed 42, speed 0.65 generated the six existing Vietnamese demo sentences. No external audio upload, API calls or paid inference. Existing audiobook Python 3.11 environment was reused; Python 3.12 and Windows compatibility remain unverified. Vocos reported a CPU fallback.
- Six short sentences took 209.587 seconds of synthesis plus 8.170 seconds model load. Final pre-PCM peak scaling prevents full-scale clipping in the checked raw/fitted PCM files; this is not a full-length throughput or listening-quality benchmark.
- Replaced Linh voice in the same 30-second composition. H.264/AAC 1080x1920, 30.000 seconds; full decode passed. Output frame checked for subtitles/blur/watermark. Original audio is muted. Measured fitted speech does not overlap cues or exceed the clip; first cue borrows approximately 0.232 seconds from the following gap.
- User listened to this 30-second reference-voice demo and accepted it as satisfactory (2026-12-12: "ok ổn rồi đó"). This is sample-level listening acceptance, not a scored 30-cue quality gate or a verified reference transcript. The previous translation-quality limits still apply.
- Artifacts: `work/feasibility/mac-voice-clone/frameflow-vi-reference-demo.mp4`, `reference-then-generated.wav` (reference then six new sentences), `manifest.json`, `pcm-validation.json`, `asset-identity.json` and `README.md`. Previous Linh demo is retained.

## Parallel local probes (2026-12-12)

- **Background retention:** torchaudio `HDEMUCS_HIGH_MUSDB_PLUS` (HDemucs, not htdemucs), CPU/4 threads, split the same 30-second clip into vocals/background. Inference 10.370 seconds, total 22.035 seconds including first checkpoint download/load, peak process-tree RSS 1,467,465,728 bytes. Stems are 30 seconds. New `work/feasibility/mac-separation/frameflow-vi-with-background.mp4` combines background plus the accepted reference-generated Vietnamese track; H.264/AAC, 1080x1920, 30.000 seconds, full decode exit 0. Speech leakage and lost sound effects remain pending user listening. This single sample does not meet the full separation gate.
- **Independent F5 Python 3.12:** isolated environment under `work/feasibility/frameflow-runtime/`, torch/torchaudio 2.5.1, NumPy 1.26.4, Transformers 4.46.3, pyarrow 17.0.0. CPU model/Vocos loading passed. One MPS sentence at 32 steps/speed 0.65 completed in 31.792 seconds plus 5.472 seconds model load; its 1.472-second WAV hash exactly matches the earlier Python 3.11 sample. First import failed with pyarrow 26 requiring NumPy 2; pinning pyarrow 17 resolved it. Original audiobook environment/assets unchanged. Windows, clean-target packaging and full-length synthesis remain unverified.

## Remaining unverified gates / next experiments (current)

- Labelled OCR/ASR reference transcription and the quantitative thresholds in the feasibility plan.
- OCR candidate comparison with PaddleOCR and full three-clip sample set.
- ASR candidate comparison with faster-whisper and SenseVoice/Paraformer.
- Demucs/audio-separator source separation.
- Automatic translation-provider and two-provider TTS comparison (requires provider choice, credentials and spend cap); the local Linh sample above does not fulfill this gate.
- Full five-minute render with Vietnamese subtitle/voice, blur and watermark.
- Bilibili full media download, Douyin and RedNote Windows download.
- Clean-target packaging and ten-video batch.

## Packaging and runtime decision (2026-12-13, user decision)

Packaging mechanism: pbs-uv

- Decided by the user on 2026-12-13: python-build-standalone + uv. No PyInstaller requirements file is needed.
- Python runtime: python-build-standalone 20261211, CPython 3.12.16 `install_only` for aarch64-apple-darwin and x86_64-pc-windows-msvc (`packaging/pins/python-runtime.json`).
- Bundled third-party tools: FFmpeg 9.1 with libass/freetype/harfbuzz/libx264 (macOS arm64: Martin Riedl static release build, two downloads; Windows x64: Gyan.dev full_build-shared, adds NVENC/CUDA), and yt-dlp 2026.12.06 (same version as the engine baseline). Pins in `packaging/pins/`. Build flags were read from the downloaded binaries; the binaries were not executed during pinning, so running them on each target remains part of the PKG acceptance items.
- Engine extras bundled in the first build: `ocr` (RapidOCR / rapidocr-onnxruntime), `asr` (faster-whisper; the only ASR adapter in the app — MLX Whisper was probed in Phase 0 but has no adapter), `separation` (torchaudio HDemucs). The user also decided to add local F5-TTS Vietnamese voice synthesis; its extra is added together with that adapter.
- Subtitle font: Noto Sans v2.015 hinted Regular + OFL.txt, committed under `engine/frameflow/media/render/fonts/`.
