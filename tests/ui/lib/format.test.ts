import { expect, it } from "vitest";
import { formatBytes, formatDurationMs } from "@/lib/format";

it.each([[null, "—"], [0, "0:00"], [65_000, "1:05"], [3_725_000, "1:02:05"]] as const)("formatDurationMs(%s)", (ms, out) => expect(formatDurationMs(ms)).toBe(out));
it("formatBytes", () => { expect(formatBytes(1_572_864)).toBe("1.5 MB"); expect(formatBytes(512)).toBe("512 B"); expect(formatBytes(2048)).toBe("2.0 KB"); });
