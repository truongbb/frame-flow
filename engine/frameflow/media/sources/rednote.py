"""RedNote / Xiaohongshu URL recognition and canonicalization.

Share links (xhslink.com) resolve to a note only after redirects; the note ID is then
filled in by the adapter's inspect step. Note pages keep only the share token
parameters the page needs (xsec_token, xsec_source); tracking parameters are dropped.
"""

from __future__ import annotations

import re
from urllib.parse import SplitResult, parse_qsl, urlencode

from frameflow.domain.enums import Platform
from frameflow.media.sources.base import SourceReference

SHORT_HOSTS = frozenset({"xhslink.com", "www.xhslink.com"})
NOTE_HOSTS = frozenset({"xiaohongshu.com", "www.xiaohongshu.com", "rednote.com", "www.rednote.com"})
NOTE_PATH = re.compile(r"^/(?:explore|discovery/item)/([0-9a-f]{24})/?$")
SHORT_PATH = re.compile(r"^/((?:[a-z]/)?[0-9A-Za-z]{4,24})/?$")
KEPT_QUERY = ("xsec_token", "xsec_source")


def parse_rednote_url(url: SplitResult) -> SourceReference | None:
    host = url.hostname or ""
    if host in SHORT_HOSTS:
        m = SHORT_PATH.match(url.path)
        if m is None:
            return None
        return SourceReference(Platform.rednote, f"https://xhslink.com/{m.group(1)}", None)
    if host not in NOTE_HOSTS:
        return None
    m = NOTE_PATH.match(url.path)
    if m is None:
        return None
    note_id = m.group(1)
    kept = [(k, v) for k, v in parse_qsl(url.query, keep_blank_values=False) if k in KEPT_QUERY]
    kept.sort(key=lambda kv: KEPT_QUERY.index(kv[0]))
    ref = f"https://www.xiaohongshu.com/explore/{note_id}"
    if kept:
        ref += "?" + urlencode(kept)
    return SourceReference(Platform.rednote, ref, note_id)
