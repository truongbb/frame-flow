"""Split synthesis text into chunks of at most 120 characters (R2-7).

Split at sentence/clause punctuation first; a piece still longer than the limit is split at its
last whitespace within the limit, else hard-split at the limit. Each chunk is one native call:
the uninterruptible unit between cancellation checks.
"""

from __future__ import annotations

import re

from frameflow.media.tts_local.identity import MAX_CHUNK_CHARS

_CLAUSE = re.compile(r"[^.!?…;:,。！？；：，、]*[.!?…;:,。！？；：，、]+|[^.!?…;:,。！？；：，、]+")


def _split_long(piece: str, limit: int) -> list[str]:
    out: list[str] = []
    rest = piece.strip()
    while len(rest) > limit:
        cut = rest.rfind(" ", 0, limit + 1)
        if cut <= 0:
            cut = limit
        out.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        out.append(rest)
    return out


def split_text(text: str, limit: int = MAX_CHUNK_CHARS) -> list[str]:
    normalized = " ".join(text.split())
    if not normalized:
        return []
    pieces: list[str] = []
    for match in _CLAUSE.finditer(normalized):
        piece = match.group(0).strip()
        if piece:
            pieces.extend(_split_long(piece, limit))
    chunks: list[str] = []
    for piece in pieces:
        if chunks and len(chunks[-1]) + 1 + len(piece) <= limit:
            chunks[-1] = f"{chunks[-1]} {piece}"
        else:
            chunks.append(piece)
    return chunks
