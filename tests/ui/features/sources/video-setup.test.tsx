import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { VideoSetupPage, type VideoSetupDraft } from "@/features/sources/VideoSetupPage";
import { stubRect } from "../../setup";

const draft: VideoSetupDraft = { boxes: [
  { id: "sub", kind: "subtitle", label: "Subtitle box", tone: "region", rect: { x: 0.1, y: 0.7, width: 0.8, height: 0.2 } },
], watermarkText: "", brightness: 0 };
function Harness({ onChange = vi.fn(), onSave = vi.fn(), onStart = vi.fn(), busy = false, dirty = false, conflict = null as string | null } = {}) {
  const [value, setValue] = useState(draft);
  return <VideoSetupPage title="Clip one" frame={{ src: null, kind: "image", width: 1920, height: 1080 }} value={value}
    onChange={(next) => { setValue(next); onChange(next); }} onSave={onSave} onStart={onStart} busy={busy} dirty={dirty} conflict={conflict}
    voicePanel={<p>Reference voice picker</p>} presetPanel={<p>Preset picker</p>} advancedExtraction={<a href="#advanced">Advanced extraction</a>} />;
}
describe("Video setup shell", () => {
  it("shows the stage and integration panels, keeping unsaved Start disabled", () => {
    render(<Harness dirty />);
    expect(screen.getByRole("heading", { name: "Clip one" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Voice" })).toHaveTextContent("Reference voice picker");
    expect(screen.getByRole("region", { name: "Preset" })).toHaveTextContent("Preset picker");
    expect(screen.getByRole("link", { name: "Advanced extraction" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
    expect(screen.getByText("Save setup before starting")).toBeInTheDocument();
  });
  it("draws the selected kind and preserves the subtitle box", async () => {
    const change = vi.fn();
    render(<Harness onChange={change} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Draw logo box" }));
    const surface = screen.getByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    fireEvent.pointerDown(surface, { clientX: 50, clientY: 25, pointerId: 1, button: 0 });
    fireEvent.pointerMove(surface, { clientX: 250, clientY: 100, pointerId: 1 });
    fireEvent.pointerUp(surface, { clientX: 250, clientY: 100, pointerId: 1 });
    expect(change.mock.lastCall![0].boxes).toEqual(expect.arrayContaining([
      draft.boxes[0], expect.objectContaining({ kind: "logo", tone: "mask", rect: { x: 0.05, y: 0.05, width: 0.2, height: 0.15 } }),
    ]));
  });
  it("calls real save/start callbacks and blocks them while busy or conflicted", async () => {
    const save = vi.fn(), start = vi.fn();
    const view = render(<Harness onSave={save} onStart={start} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Save setup" }));
    await user.click(screen.getByRole("button", { name: "Start" }));
    expect(save).toHaveBeenCalledTimes(1);
    expect(start).toHaveBeenCalledTimes(1);
    view.rerender(<Harness onSave={save} onStart={start} conflict="Settings changed elsewhere" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Settings changed elsewhere");
    expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
    view.rerender(<Harness busy />);
    expect(screen.getByRole("button", { name: "Save setup" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Draw watermark" })).toBeDisabled();
  });
});
