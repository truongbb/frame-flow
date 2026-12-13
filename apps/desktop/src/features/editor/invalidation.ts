import type { DraftSegment, EditorDraft } from "./model";
export type SegmentMarker =
  | "unsaved"
  | "invalid"
  | "translation_pending"
  | "translation_stale"
  | "context_stale"
  | "translation_failed"
  | "voice_missing"
  | "voice_stale"
  | "voice_failed"
  | "needs_review";
export function segmentMarkers(
  seg: DraftSegment,
  d: EditorDraft,
  errors: Record<string, string[]>,
): SegmentMarker[] {
  const m: SegmentMarker[] = [];
  const prefix = `segments[${seg.id}]`;
  if (
    d.commands.some(
      (c) => (c.op === "patch" || c.op === "delete") && c.id === seg.id,
    ) ||
    d.commands.some((c) => c.op === "create" && c.draft_id === seg.id)
  )
    m.push("unsaved");
  if (Object.keys(errors).some((k) => k.startsWith(prefix))) m.push("invalid");
  if (seg.translation_status === "pending") m.push("translation_pending");
  if (seg.translation_status === "stale") m.push("translation_stale");
  if (seg.translation_status === "context_stale") m.push("context_stale");
  if (seg.translation_status === "failed") m.push("translation_failed");
  if (seg.review_status === "needs_review") m.push("needs_review");
  const committed = seg.committed;
  if (committed?.voice.state === "missing") m.push("voice_missing");
  if (committed?.voice.state === "stale") m.push("voice_stale");
  if (committed?.voice.state === "failed") m.push("voice_failed");
  return m;
}
export interface OutputStatus {
  render: "none" | "current" | "stale";
  preview: "none" | "current" | "stale";
  voiceTrack: "current" | "stale" | "missing";
}
export function outputStatus(d: EditorDraft): OutputStatus {
  return {
    render: d.base.dependencies.render.state,
    preview: d.base.dependencies.preview_render.state,
    voiceTrack: d.base.dependencies.voice_track.state,
  };
}
