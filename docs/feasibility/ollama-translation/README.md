# Local zh→vi translation through Ollama (2026-12-13)

Machine: M1, 16 GB. Ollama 0.40.22. Prompt: FrameFlow `SUPPORTED_PROMPT_REVISIONS[1]`, schema
`TRANSLATION_SCHEMA`, `think: false`, temperature 0, seed 42, `num_ctx` 8192.
Command: `uv run python docs/feasibility/ollama-translation/probe.py <model>` (needs Ollama running
and the model pulled). Inputs: the six RedNote OCR cues (`work/feasibility/mac-vietnamese-demo/
segments.json`) and eleven ASR cues (`work/feasibility/mac-ocr-asr/asr-raw.json`), one request each.

| Model | IDs complete, in order | Lines with Chinese left | Time per request | Notes |
|---|---|---|---|---|
| qwen2.5:7b (Q4_K_M) | yes | 4 / 17 | 7.6–12.2 s | "máo béo vừa蒸好", mistranslated dish names — rejected |
| qwen3:8b (Q4_K_M) | yes | 0 / 17 | 10.7–12 s; shorten 1.7 s | fluent; 馒头/馍 rendered "bánh mì" (glossary fixes) |

Not measured: a scored quality set, long videos, Windows/RTX 2060.
