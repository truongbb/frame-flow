"""Strict prompts for Vietnamese recap script generation."""

from __future__ import annotations

import json
from typing import Any


def build_script_prompt(
    *, source_language: str, scenes: list[dict[str, Any]], transcript: object, style: str
) -> list[dict[str, Any]]:
    evidence = json.dumps(
        {"source_language": source_language, "scenes": scenes, "transcript": transcript},
        ensure_ascii=False,
    )
    system = (
        "Bạn là biên tập viên recap. Viết bằng tiếng Việt, ngôi thứ ba, giọng kể rõ ràng. "
        "Chỉ sử dụng thông tin có trong bằng chứng. Không bịa, không suy đoán, không thêm tên/sự kiện. "
        'Trả về duy nhất JSON hợp lệ dạng {"segments":[{"scene_id":string,"start_ms":number,"end_ms":number,"text":string}]}.'
    )
    user = f"Phong cách: {style}. Ngôn ngữ nguồn: {source_language}. Bằng chứng:\n{evidence}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def build_regeneration_prompt(
    existing_segments: list[dict[str, Any]], instructions: str
) -> list[dict[str, Any]]:
    return [
        {
            "role": "system",
            "content": "Chỉnh sửa kịch bản tiếng Việt ngôi thứ ba theo yêu cầu. Không bịa chi tiết. Chỉ trả JSON strict với khóa segments.",
        },
        {
            "role": "user",
            "content": json.dumps(
                {"segments": existing_segments, "instructions": instructions}, ensure_ascii=False
            ),
        },
    ]
