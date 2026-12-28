from __future__ import annotations

import re

LANGUAGE_LABELS = {
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "vi": "Vietnamese",
    "en": "English",
}


def detect_source_language(transcript: str) -> str:
    text = transcript or ""
    counts = {
        "ja": len(re.findall(r"[\u3040-\u30ff]", text)),
        "ko": len(re.findall(r"[\uac00-\ud7af]", text)),
        "zh": len(re.findall(r"[\u4e00-\u9fff]", text)),
        "vi": len(re.findall(r"[ăâđêôơưĂÂĐÊÔƠƯ]", text)),
    }
    if re.search(r"(xin|chao|chào|toi|tôi|khong|không)", text, re.IGNORECASE):
        counts["vi"] += 1
    code = max(counts, key=counts.__getitem__)
    return code if counts[code] else "en"


def language_label(code: str) -> str:
    return LANGUAGE_LABELS.get(code, code)
