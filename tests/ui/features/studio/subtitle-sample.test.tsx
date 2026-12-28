import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { SubtitleSample } from "@/features/studio/StageRegionEditor";
import { SAMPLE_LINE } from "@/features/sources/video-setup-model";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import type { SubtitleStyle } from "@/lib/api/types";

const RECT = { x: 0.1, y: 0.8, width: 0.8, height: 0.1 };
function line(style: Partial<SubtitleStyle>) {
  const { container } = render(<SubtitleSample style={{ ...DEFAULT_RENDER_SPEC.subtitle_style, ...style }} rect={RECT} frameHeight={1000} />);
  return container.querySelector("span") as HTMLElement;
}

describe("subtitle sample line", () => {
  it("draws the style's weight, not a fixed semibold", () => {
    expect(line({}).style.fontWeight).toBe("400");
    expect(line({ font_weight: 800 }).style.fontWeight).toBe("800");
    expect(line({}).className).not.toContain("font-semibold");
  });

  it("rounds the background by the style's px in the box's own scale, or fully for a pill", () => {
    // The box is 100px tall, so a 20px radius is 20cqh of it.
    expect(line({ background_rgba: "#FFFFFFFF", background_shape: "rounded", background_radius_px: 20 }).style.borderRadius).toBe("20cqh");
    expect(line({ background_rgba: "#FFFFFFFF", background_shape: "pill" }).style.borderRadius).toBe("9999px");
    expect(line({ background_rgba: "#FFFFFFFF", background_shape: "square" }).style.borderRadius).toBe("");
    expect(line({ background_rgba: null, background_shape: "pill" }).style.borderRadius).toBe("");
  });

  it("keeps the sample text", () => {
    expect(line({}).textContent).toBe(SAMPLE_LINE);
  });
});
