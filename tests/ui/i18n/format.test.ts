import { expect, it } from "vitest";
import { formatBytes, formatDateTime, formatDurationMs, formatUtc } from "@/i18n/format";

it("formats bytes per locale", () => {
  expect(formatBytes(1_572_864, "en")).toBe("1.5 MB");
  expect(formatBytes(1_572_864, "vi")).toBe("1,5 MB");
  expect(formatBytes(512, "vi")).toBe("512 B");
  expect(formatBytes(2048, "en")).toBe("2.0 KB");
});
it("formats durations and tolerates missing values", () => {
  expect(formatDurationMs(0, "en")).toBe("0:00");
  expect(formatDurationMs(65_000, "vi")).toBe("1:05");
  expect(formatDurationMs(3_725_000, "vi")).toBe("1:02:05");
  expect(formatDurationMs(Number.NaN, "vi")).toBe("—");
  expect(formatDurationMs(undefined, "en")).toBe("—");
  expect(formatDurationMs(null, "vi")).toBe("—");
});
it("formats UTC timestamps in the active locale and passes through bad input", () => {
  const iso = "2026-12-16T08:05:12Z";
  expect(formatUtc(iso, "en")).toBe(new Intl.DateTimeFormat("en", { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(new Date(iso)));
  expect(formatUtc(iso, "vi")).not.toBe(formatUtc(iso, "en"));
  expect(formatUtc("not-a-date", "vi")).toBe("not-a-date");
  expect(formatUtc(null, "vi")).toBe("—");
  expect(formatDateTime(iso, "vi")).toBe(new Intl.DateTimeFormat("vi", { dateStyle: "medium", timeStyle: "medium" }).format(new Date(iso)));
});
