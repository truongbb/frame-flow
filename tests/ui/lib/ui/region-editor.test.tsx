import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { RegionEditor, type EditableRect } from "@/lib/ui/RegionEditor";
import { setActiveLocale } from "@/i18n";
import { stubRect } from "../../setup";

const frame = { src: null, kind: "image" as const, width: 1920, height: 960 };
function drag(el: Element, from: [number, number], to: [number, number]) {
  fireEvent.pointerDown(el, { clientX: from[0], clientY: from[1], pointerId: 1, button: 0 });
  fireEvent.pointerMove(el, { clientX: to[0], clientY: to[1], pointerId: 1 });
  fireEvent.pointerUp(el, { clientX: to[0], clientY: to[1], pointerId: 1 });
}
function Harness({ initial, maxRects, onChange }: { initial: EditableRect[]; maxRects?: number; onChange?(r: EditableRect[]): void }) {
  const [rects, setRects] = useState(initial);
  const [selected, setSelected] = useState<string | null>(null);
  let n = 0;
  return <RegionEditor label="Mask" frame={frame} rects={rects} selectedId={selected} onSelect={setSelected} maxRects={maxRects}
    createId={() => `new-${++n}`} onChange={(r) => { onChange?.(r); setRects(r); }} />;
}

describe("RegionEditor", () => {
  it("clamps a drag past the frame edge and rejects a zero-area rectangle", () => {
    const onChange = vi.fn();
    render(<Harness initial={[]} onChange={onChange} />);
    const surface = screen.getByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    drag(surface, [900, 400], [1300, 700]);
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange.mock.calls[0][0][0].rect).toEqual({ x: 0.9, y: 0.8, width: 0.1, height: 0.2 });
    drag(surface, [100, 100], [100, 300]);
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("status")).toHaveTextContent("Region too small");
  });
  it("moves the selected rectangle with arrow keys and resizes with shift+arrow", async () => {
    const onChange = vi.fn();
    render(<Harness initial={[{ id: "a", label: "Mask 1", rect: { x: 0.5, y: 0.5, width: 0.2, height: 0.2 } }]} onChange={onChange} />);
    const user = userEvent.setup();
    screen.getByRole("group", { name: "Mask 1" }).focus();
    await user.keyboard("{ArrowRight}");
    expect(onChange.mock.lastCall![0][0].rect).toEqual({ x: 0.51, y: 0.5, width: 0.2, height: 0.2 });
    await user.keyboard("{Shift>}{ArrowDown}{/Shift}");
    expect(onChange.mock.lastCall![0][0].rect).toEqual({ x: 0.51, y: 0.5, width: 0.2, height: 0.21 });
  });
  it("removes the selected rectangle with Delete when maxRects > 1", async () => {
    const onChange = vi.fn();
    render(<Harness maxRects={8} initial={[{ id: "a", label: "Mask 1", rect: { x: 0.1, y: 0.1, width: 0.2, height: 0.2 } }, { id: "b", label: "Mask 2", rect: { x: 0.5, y: 0.5, width: 0.2, height: 0.2 } }]} onChange={onChange} />);
    screen.getByRole("group", { name: "Mask 1" }).focus();
    await userEvent.setup().keyboard("{Delete}");
    expect(onChange.mock.lastCall![0].map((r: EditableRect) => r.id)).toEqual(["b"]);
  });
  it("does not create beyond maxRects", () => {
    const onChange = vi.fn();
    render(<Harness maxRects={2} initial={[{ id: "a", label: "Mask 1", rect: { x: 0.1, y: 0.1, width: 0.2, height: 0.2 } }, { id: "b", label: "Mask 2", rect: { x: 0.5, y: 0.5, width: 0.2, height: 0.2 } }]} onChange={onChange} />);
    const surface = screen.getByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    drag(surface, [900, 50], [990, 150]);
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getAllByRole("group")).toHaveLength(2);
  });
  it("moves a rectangle by dragging and clamps it inside the frame", () => {
    const onChange = vi.fn();
    render(<Harness initial={[{ id: "a", label: "Region", rect: { x: 0.5, y: 0.5, width: 0.2, height: 0.2 } }]} onChange={onChange} />);
    const surface = screen.getByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    const rect = screen.getByRole("group", { name: "Region" });
    fireEvent.pointerDown(rect, { clientX: 600, clientY: 300, pointerId: 1, button: 0 });
    fireEvent.pointerMove(surface, { clientX: 1500, clientY: 300, pointerId: 1 });
    fireEvent.pointerUp(surface, { clientX: 1500, clientY: 300, pointerId: 1 });
    expect(onChange.mock.lastCall![0][0].rect).toEqual({ x: 0.8, y: 0.5, width: 0.2, height: 0.2 });
  });
  it("speaks the locale in its status line", () => {
    setActiveLocale("vi");
    render(<Harness initial={[]} />);
    const surface = screen.getByTestId("region-surface");
    stubRect(surface, { left: 0, top: 0, width: 1000, height: 500 });
    drag(surface, [100, 100], [100, 300]);
    expect(screen.getByRole("status")).toHaveTextContent("Vùng quá nhỏ");
  });
});
