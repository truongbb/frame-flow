import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { BridgeProvider } from "@/app/providers";
import { WatermarkContent } from "@/features/editor/preview/WatermarkContent";
import { OutputOverlay } from "@/features/editor/preview/OverlayLayer";
import { computeStageLayout } from "@/features/editor/preview/geometry";
import type { Watermark } from "@/lib/api/types";
import { RegionEditor } from "@/lib/ui/RegionEditor";
import { createFakeNative } from "../../support/fake-native";

const mark: Watermark = {
  id: "wm", kind: "text", text: "@brand", image_artifact_id: null, rect: { x: 0.5, y: 0.9, width: 0.5, height: 0.1 },
  opacity: 1, enabled: true, font_artifact_id: null, font_size_px: 50, font_color: "#FFFFFFFF", outline_color: "#000000FF", outline_px: 2,
};
const g = { source_width: 1080, source_height: 1000, crop_x: 0, crop_y: 0, crop_width: 1080, crop_height: 1000,
  output_width: 1080, output_height: 1000, content_x: 0, content_y: 0, content_width: 1080, content_height: 1000 };
const content = (c: HTMLElement) => c.querySelector<HTMLElement>("[data-watermark-content]")!;
const show = (node: React.ReactNode) => render(<BridgeProvider native={createFakeNative()}>{node}</BridgeProvider>);

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); Reflect.deleteProperty(document, "fonts"); });

it("gives the text the whole box: no box border shrinks it", () => {
  const borderless = (box: Element) => expect(box.className).not.toMatch(/(^|\s)border/);
  for (const selectedId of ["wm", null]) {
    const { container, unmount } = show(<OutputOverlay layout={computeStageLayout(g, false, { width: 540, height: 500 }, "output")}
      geometry={g} projectId="p" masks={[]} watermarks={[mark]} selectedId={selectedId} onSelect={vi.fn()} onMaskChange={vi.fn()} onWatermarkChange={vi.fn()} />);
    borderless(content(container).parentElement!);
    // The line is still there, above the text.
    expect(content(container).nextElementSibling).toHaveClass("absolute", "inset-0", "border-accent", selectedId ? "border-2" : "border-dashed");
    unmount();
  }
  const { container } = show(<RegionEditor label="r" frame={{ src: null, kind: "image", width: 1080, height: 1000 }} selectedId={null}
    rects={[{ id: "wm", rect: mark.rect, label: "wm", tone: "watermark" }]} onSelect={vi.fn()} onChange={vi.fn()}
    renderRect={() => <WatermarkContent projectId="p" watermark={mark} outputHeight={1000} />} />);
  borderless(content(container).parentElement!);
  expect(content(container).nextElementSibling).toHaveClass("absolute", "inset-0", "border-2", "border-ok");
});

it("draws the outline as wide outside the letters as the export does", () => {
  // drawtext's borderw is the width outside the glyph; a CSS stroke is centred on the edge, so half of it is hidden.
  const { container } = show(<WatermarkContent projectId="p" watermark={mark} outputHeight={1000} />);
  expect(content(container).querySelector("span")!.style.getPropertyValue("-webkit-text-stroke")).toMatch(/^4cqh /);
});

it("puts the top of the tallest letter at the top of the box, where the export draws it", async () => {
  vi.stubGlobal("FontFace", class { load() { return Promise.resolve(this); } });
  Object.defineProperty(document, "fonts", { configurable: true, value: { add: vi.fn(), delete: vi.fn() } });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    font: "", measureText: () => ({ actualBoundingBoxAscent: 76, fontBoundingBoxAscent: 107, fontBoundingBoxDescent: 29 }),
  } as unknown as CanvasRenderingContext2D);
  const { container } = show(<WatermarkContent projectId="p" watermark={mark} outputHeight={1000} />);
  // The baseline of a 1em line is 0.5 + (1.07 - 0.29) / 2 = 0.89em down; the letters are 0.76em tall.
  await waitFor(() => expect(content(container).querySelector("span")!.style.transform).toBe("translateY(-0.13em)"));
});
