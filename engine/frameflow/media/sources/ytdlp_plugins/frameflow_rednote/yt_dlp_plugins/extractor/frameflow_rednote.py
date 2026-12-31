"""FrameFlow RedNote/Xiaohongshu extractor plugin for the standalone yt-dlp executable.

Loaded with ``--plugin-dirs <ytdlp_plugins>`` and selected with ``--use-extractors
frameflow:rednote``. Ported from the Phase-0 probe (work/feasibility/rednote): follows
share links, recognizes rednote.com aliases, requires public note data and reuses the
upstream XiaoHongShu format parsing. It depends on yt-dlp internals pinned in Phase 0
(2026.12.06) and must be regression-checked when yt-dlp is updated. It never solves
CAPTCHAs or bypasses login; a login page is reported as AUTH_REQUIRED.
"""

import re
from urllib.parse import urlsplit

from yt_dlp.extractor.xiaohongshu import XiaoHongShuIE
from yt_dlp.networking import Request
from yt_dlp.networking.exceptions import HTTPError, RequestError
from yt_dlp.utils import ExtractorError, js_to_json

HOSTS = {
    "xhslink.com",
    "www.xhslink.com",
    "rednote.com",
    "www.rednote.com",
    "xiaohongshu.com",
    "www.xiaohongshu.com",
}
NOTE = re.compile(r"/(?:explore|discovery/item)/([0-9a-f]{24})(?:/|$)")
AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
SITE_REFERER = "https://www.xiaohongshu.com/"


def classify_url(url):
    parts = urlsplit(url)
    if parts.hostname not in HOSTS:
        raise ExtractorError("UNEXPECTED_REDIRECT: left the RedNote site", expected=True)
    match = NOTE.search(parts.path)
    return (match.group(1) if match else None), "login" in parts.path.lower()


def cover_thumbnails(note):
    """The note's covers, full image first in preference.

    Upstream lists ``urlDefault`` and ``urlPre`` (a heavily compressed preview) with the same
    width and height and no preference, so yt-dlp breaks the tie by comparing the URLs and
    can save the blocky preview. Give the full image the higher preference instead.
    """
    thumbnails = []
    images = note.get("imageList") if isinstance(note, dict) else None
    for image in images if isinstance(images, list) else []:
        if not isinstance(image, dict):
            continue
        size = {
            k: image[k] for k in ("width", "height") if isinstance(image.get(k), int) and image[k] > 0
        }
        for key, preference in (("urlDefault", 1), ("urlPre", -10)):
            url = image.get(key)
            if isinstance(url, str) and url.startswith("//"):
                url = "https:" + url
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                thumbnails.append({"url": url, "preference": preference, **size})
    return thumbnails


def parse_note(state, note_id):
    item = state.get("note", {}).get("noteDetailMap", {}).get(note_id, {})
    note = item.get("note", {}) if isinstance(item, dict) else {}
    if not isinstance(note, dict) or not note:
        raise ExtractorError("NOTE_UNAVAILABLE: public note data is absent", expected=True)
    return note


class FrameFlowRedNoteIE(XiaoHongShuIE):
    IE_NAME = "frameflow:rednote"
    _VALID_URL = (
        r"https?://(?:www\.)?(?:xhslink\.com/[^\s]+|(?:rednote|xiaohongshu)\.com/"
        r"(?:explore|discovery/item)/[0-9a-f]+[^\s]*)"
    )

    def _real_extract(self, url):
        try:
            response = self._downloader.urlopen(Request(url, headers={"User-Agent": AGENT}))
        except HTTPError as err:
            raise ExtractorError(
                f"Unable to download webpage: HTTP Error {err.status}", expected=True
            ) from err
        except RequestError as err:
            raise ExtractorError(
                f"Unable to download webpage: <urlopen error {err}>", expected=True
            ) from err
        try:
            final_url = response.url
            page = response.read().decode("utf-8", "replace")
        finally:
            response.close()
        note_id, login = classify_url(final_url)
        if login:
            raise ExtractorError("AUTH_REQUIRED: source returned its login page", expected=True)
        if note_id is None:
            raise ExtractorError("NOTE_UNAVAILABLE: no note identity in final URL", expected=True)
        state = self._search_json(
            r"window\.__INITIAL_STATE__\s*=",
            page,
            "initial state",
            note_id,
            transform_source=js_to_json,
            fatal=False,
            default={},
        )
        note = parse_note(state, note_id)
        original_download = self._download_webpage
        self._download_webpage = lambda *args, **kwargs: page
        try:
            result = super()._real_extract(final_url)
        finally:
            self._download_webpage = original_download
        if not result.get("formats"):
            raise ExtractorError(
                "NO_VIDEO: note exposes no downloadable video streams", expected=True
            )
        result["id"] = note_id
        covers = cover_thumbnails(note)
        if covers:
            result["thumbnails"] = covers
        result["http_headers"] = {"User-Agent": AGENT, "Referer": SITE_REFERER}
        return result

    @classmethod
    def _match_id(cls, url):
        note_id, _ = classify_url(url)
        return note_id or urlsplit(url).path.rstrip("/").split("/")[-1]
