"""Canonical acceptance registry (M8 runbook table, in binding order)."""
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

Platform = Literal["mac", "windows", "any"]
Performer = Literal["agent", "user", "agent+user"]

@dataclass(frozen=True)
class AcceptanceItem:
    id: str
    title: str
    canonical_ref: str
    platforms: tuple[Platform, ...]
    performer: Mapping[Platform, Performer]

ACCEPTANCE_ITEMS: tuple[AcceptanceItem, ...] = (
    AcceptanceItem('PKG-01', 'Mac ARM64 bundle from pins, verify 0 problems', 'T12 l.685–686', ('mac',), MappingProxyType({'mac': 'agent'})),
    AcceptanceItem('PKG-02', 'Windows x64 bundle from pins, verify 0 problems', 'T12 l.685–686', ('windows',), MappingProxyType({'windows': 'user'})),
    AcceptanceItem('PKG-03', 'Clean-target launch without global Python/FFmpeg, short render', 'T12 l.689; feasibility Packaging gate', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('PKG-04', 'FFmpeg hash verified at runtime; license notices installed', 'T12 l.686', ('mac', 'windows'), MappingProxyType({'mac': 'agent', 'windows': 'user'})),
    AcceptanceItem('PKG-05', 'Baseline yt-dlp copied to app data on first launch; version shown', 'T12 l.686, 688', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('PKG-06', 'User-controlled models folder with install progress', 'T12 l.687', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('PKG-07', 'Diagnostics: capabilities, backends, yt-dlp version, actionable error', 'T12 l.688', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('PKG-08', 'App quit/kill leaves no sidecar, FFmpeg or yt-dlp process', 'T12 l.690', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('PKG-09', 'Real hardware probes: VideoToolbox (Mac), CUDA + NVENC (Windows)', 'T12 l.691', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('PKG-10', 'CPU fallback encoder (libx264)', 'T12 l.691', ('mac', 'windows'), MappingProxyType({'mac': 'agent', 'windows': 'user'})),
    AcceptanceItem('PKG-11', 'Private app-data folder permissions', 'T12 l.690', ('mac', 'windows'), MappingProxyType({'mac': 'agent', 'windows': 'user'})),
    AcceptanceItem('PKG-12', 'Project folder relocation', 'T12 l.690', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('PKG-13', 'Signing/notarization documented as future work', 'T12 l.692', ('any',), MappingProxyType({'any': 'agent'})),
    AcceptanceItem('ACC-01', 'Local MP4 end to end', 'T13 l.698', ('mac', 'windows'), MappingProxyType({'mac': 'user', 'windows': 'user'})),
    AcceptanceItem('ACC-02', 'Bilibili end to end with cookies', 'T13 l.699', ('mac', 'windows'), MappingProxyType({'mac': 'user', 'windows': 'user'})),
    AcceptanceItem('ACC-03', 'Douyin end to end with cookies', 'T13 l.699', ('mac', 'windows'), MappingProxyType({'mac': 'user', 'windows': 'user'})),
    AcceptanceItem('ACC-04', 'yt-dlp update and rollback', 'T13 l.699', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('ACC-05', 'OCR mode timestamps and quality', 'T13 l.700', ('mac', 'windows'), MappingProxyType({'mac': 'user', 'windows': 'user'})),
    AcceptanceItem('ACC-06', 'ASR mode timestamps and quality', 'T13 l.700', ('mac', 'windows'), MappingProxyType({'mac': 'user', 'windows': 'user'})),
    AcceptanceItem('ACC-07', 'Blur, watermark, subtitle, 9:16, background-only, mix', 'T13 l.701', ('mac', 'windows'), MappingProxyType({'mac': 'user', 'windows': 'user'})),
    AcceptanceItem('ACC-08', '10 × ≈5-minute preset batch with metrics', 'T13 l.702', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('ACC-09', 'Restart during download', 'T13 l.703', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('ACC-10', 'Restart during separation', 'T13 l.703', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('ACC-11', 'Restart during extraction', 'T13 l.703', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('ACC-12', 'Restart during TTS', 'T13 l.703', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('ACC-13', 'Restart during render (graceful and hard kill)', 'T13 l.703', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
    AcceptanceItem('ACC-14', 'Dedupe', 'T13 l.704', ('mac',), MappingProxyType({'mac': 'user'})),
    AcceptanceItem('ACC-15', 'Cache reuse', 'T13 l.704', ('mac',), MappingProxyType({'mac': 'agent+user'})),
    AcceptanceItem('ACC-16', 'Output manifest contents, no secrets', 'T13 l.704', ('mac',), MappingProxyType({'mac': 'agent'})),
    AcceptanceItem('ACC-17', 'Retention cleanup keeps pinned artifacts', 'T13 l.704', ('mac',), MappingProxyType({'mac': 'agent+user'})),
    AcceptanceItem('ACC-18', 'Spend cap blocks sending', 'T13 l.704', ('mac',), MappingProxyType({'mac': 'user'})),
    AcceptanceItem('ACC-19', 'Provider key and cookie redaction in logs', 'T13 l.704', ('mac', 'windows'), MappingProxyType({'mac': 'agent', 'windows': 'user'})),
    AcceptanceItem('ACC-20', 'Segment create/patch/split/merge/delete via saves', 'T13 l.705', ('mac',), MappingProxyType({'mac': 'user'})),
    AcceptanceItem('ACC-21', 'Hybrid mismatch review', 'T13 l.705', ('mac',), MappingProxyType({'mac': 'user'})),
    AcceptanceItem('ACC-22', 'outcome_unknown acknowledged retry', 'T13 l.705', ('mac',), MappingProxyType({'mac': 'user'})),
    AcceptanceItem('ACC-23', 'Reconnect ordering', 'T13 l.705', ('mac',), MappingProxyType({'mac': 'user'})),
    AcceptanceItem('ACC-24', 'Snapshot stability under concurrent edits', 'T13 l.705', ('mac',), MappingProxyType({'mac': 'user'})),
    AcceptanceItem('ACC-25', 'Solid masking', 'T13 l.705', ('mac',), MappingProxyType({'mac': 'user'})),
    AcceptanceItem('ACC-26', 'Immutable watermark assets', 'T13 l.705', ('mac',), MappingProxyType({'mac': 'user'})),
    AcceptanceItem('ACC-27', 'Output-time SRT/VTT at speed 2.0 and 0.5', 'T13 l.705', ('mac',), MappingProxyType({'mac': 'agent+user'})),
    AcceptanceItem('ACC-28', 'Seek and voice sync (WKWebView / WebView2)', 'T13 l.705', ('mac', 'windows'), MappingProxyType({'mac': 'user', 'windows': 'user'})),
    AcceptanceItem('ACC-29', 'JASSUB preview vs preview-render subtitle frame', 'feasibility Packaging gate; canonical l.404', ('mac', 'windows'), MappingProxyType({'mac': 'user', 'windows': 'user'})),
    AcceptanceItem('ACC-30', 'Definition of done, composite of the above', 'canonical l.716', ('mac', 'windows'), MappingProxyType({'mac': 'agent+user', 'windows': 'user'})),
)
