# Task 4 report

Implemented deterministic recap understanding primitives in `engine/frameflow/services/recap/`.

- Added language detection and labels for Japanese, Korean, Chinese, Vietnamese, and English.
- Added timestamp cue and scene map models with deterministic gap-based scene boundaries and confidence.
- Added `understand_item` producing transcript, language, scenes, review status, and config hash without fabricated content.
- Added optional `language` argument to extraction ASR transcribe seam while preserving default `zh` behavior.

Commit: `3f6baa8 feat: add recap understanding pipeline`.

Focused pytest execution could not run because this checkout has no `rtk` executable and no pytest executable available through the command runner.

## Follow-up integration

- Understanding now loads imported recap artifacts and invokes the extraction ASR/OCR adapters.
- ASR receives selected `ja`, `ko`, `zh`, or `vi` language codes. Legacy extraction defaults remain intact.
- Transcript artifacts are persisted with SHA-256 metadata and transcript/scenes routes read the persisted JSON.
- Added scene sampling boundary and deterministic confidence calculation. Low confidence produces `needs_review`.
- Verification: `133 passed, 1 skipped` focused recap, worker/API, and extraction tests. Understanding/scene subset: `39 passed`.

## Multimodal boundary

Added `optional_multimodal`, an explicit no-op unless a selected connection advertises media support and sampled frames exist. It uses `generate_turn` with protocol media parts and returns only the provider request reference. Exceptions and unsupported capabilities remain no-op without exposing credentials.

Verification remains `133 passed, 1 skipped` focused suite and `39 passed` understanding/scenes subset.
