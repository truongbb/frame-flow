import { existsSync, readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { render, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { BridgeProvider } from "@/app/providers";
import { BUNDLED_FONT_URLS } from "@/features/editor/preview/bundled-fonts";
import type { CreateSubtitleRenderer } from "@/features/editor/preview/SubtitleLayer";
import { VideoCanvas } from "@/features/editor/preview/VideoCanvas";
import { draftFromState } from "@/features/editor/model";
import { createFakeNative } from "../../support/fake-native";
import { fixtureEditorState, fixturePreview } from "./fixtures";

const ENGINE_FONTS = resolve(process.cwd(), "../../engine/frameflow/media/render/fonts");

it("ships every font file the engine renders subtitles with", () => {
  expect(Object.keys(BUNDLED_FONT_URLS).sort()).toEqual(readdirSync(ENGINE_FONTS).filter((f) => /\.(ttf|otf)$/.test(f)).sort());
});

it("gives the subtitle renderer a bundled font that exists in the build, not a path nothing serves", async () => {
  const create = vi.fn<CreateSubtitleRenderer>(() => ({ setTrack() {}, setTime() {}, resize() {}, destroy() {} }));
  const editor = fixtureEditorState();
  const geometry = { source_width: 720, source_height: 1280, crop_x: 0, crop_y: 0, crop_width: 720, crop_height: 1280,
    output_width: 720, output_height: 1280, content_x: 0, content_y: 0, content_width: 720, content_height: 1280 };
  const manifest = { ...fixturePreview(editor), geometry, fonts: [{ family: "Noto Sans", artifact_id: null, sha256: "0".repeat(64), bundled_file: "NotoSans-Regular.ttf" }] };
  render(<BridgeProvider native={createFakeNative()}>
    <VideoCanvas projectId="p1" manifest={manifest} draft={draftFromState(editor)} ass={"[Script Info]\nDialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,A"} geometry={manifest.geometry} mode="output"
      renderedArtifactId={null} selectedOverlayId={null} onSelectOverlay={() => {}} onMaskChange={() => {}} onWatermarkChange={() => {}} onTime={() => {}}
      createRenderer={create} />
  </BridgeProvider>);
  await waitFor(() => expect(create.mock.calls.at(-1)?.[1].fonts).toEqual({ "noto sans": BUNDLED_FONT_URLS["NotoSans-Regular.ttf"] }));
  const path = decodeURIComponent(BUNDLED_FONT_URLS["NotoSans-Regular.ttf"]!.replace(/^\/@fs/, "").replace(/[?#].*$/, ""));
  expect(existsSync(path)).toBe(true);
  expect(readFileSync(path).readUInt32BE(0)).toBe(0x00010000);   // a TrueType file
});
