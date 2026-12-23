import { afterEach, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import { JobProgress } from "@/lib/ui/JobProgress";
import { setActiveLocale } from "@/i18n";

afterEach(() => vi.useRealTimers());

it("shows elapsed time from the engine timestamp across remount and initialization", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-16T08:05:10Z"));
  const props = { label: "Downloading · 1 MiB / 4 MiB · 512 KiB/s", progress: 0.25, startedAt: "2026-12-16T08:00:00Z" };
  const view = render(<JobProgress {...props} />);
  expect(screen.getByLabelText("Elapsed time")).toHaveTextContent("Elapsed 05:10");
  expect(screen.getByText(/1 MiB \/ 4 MiB · 512 KiB\/s/)).toHaveTextContent("25%");
  act(() => vi.advanceTimersByTime(2000));
  expect(screen.getByLabelText("Elapsed time")).toHaveTextContent("Elapsed 05:12");
  view.unmount();
  const resumed = render(<JobProgress {...props} label="Initializing · Waiting for system resources" />);
  expect(screen.getByLabelText("Elapsed time")).toHaveTextContent("Elapsed 05:12");
  expect(screen.getByRole("progressbar")).not.toHaveAttribute("value");
  resumed.rerender(<JobProgress {...props} startedAt="2026-12-16T08:05:12Z" />);
  expect(screen.getByLabelText("Elapsed time")).toHaveTextContent("Elapsed 00:00");
  resumed.rerender(<JobProgress label="Queued" />);
  expect(screen.queryByLabelText("Elapsed time")).toBeNull();
  expect(vi.getTimerCount()).toBe(0);
});

it("does not invent elapsed time for missing or invalid timestamps", () => {
  const view = render(<JobProgress label="Processing" />);
  expect(screen.queryByLabelText("Elapsed time")).toBeNull();
  view.rerender(<JobProgress label="Processing" startedAt="invalid" />);
  expect(screen.queryByLabelText("Elapsed time")).toBeNull();
});

it("keeps measured translation progress unchanged while only the elapsed clock advances", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-17T08:01:57Z"));
  const view = render(<JobProgress label="Translating" progress={1 / 3} startedAt="2026-12-17T08:00:00Z" />);
  const bar = screen.getByRole("progressbar");
  expect(screen.getByText(/Translating · 33%/)).toBeVisible();
  act(() => vi.advanceTimersByTime(3000));
  expect(screen.getByRole("progressbar")).toBe(bar);
  expect(bar).toHaveAttribute("value", String(1 / 3));
  expect(screen.getByLabelText("Elapsed time")).toHaveTextContent("02:00");
  view.rerender(<JobProgress label="Voice queued" progress={null} />);
  expect(screen.getByRole("progressbar")).not.toHaveAttribute("value");
  expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuetext", "Waiting for progress");
  expect(screen.queryByText(/33%/)).toBeNull();
});

it("shows the waiting and elapsed text in Vietnamese", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-16T08:05:10Z"));
  setActiveLocale("vi");
  render(<JobProgress label="Voice queued" progress={null} startedAt="2026-12-16T08:00:00Z" />);
  expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuetext", "Đang chờ tiến độ");
  expect(screen.getByLabelText("Thời gian đã chạy")).toHaveTextContent("Đã chạy 05:10");
});
