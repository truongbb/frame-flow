import { describe, expect, it } from "vitest";
import { transcriptFromText, TRANSCRIPT_MAX } from "@/features/sources/transcript-file";

describe("reference transcript import", () => {
  it("preserves plain text, including numbers and Vietnamese words", () => {
    expect(transcriptFromText("\uFEFFXin chào\r\n2026   các bạn", "voice.txt")).toBe("Xin chào 2026 các bạn");
  });
  it("extracts only spoken SRT cue text", () => {
    const srt = "1\r\n00:00:01,000 --> 00:00:02,500\r\n<i>Xin chào</i>\r\n\r\n2\r\n00:00:03,000 --> 00:00:04,000\r\n{\\an8}các bạn";
    expect(transcriptFromText(srt, "voice.srt")).toBe("Xin chào các bạn");
  });
  it("ignores VTT metadata, styles, notes and named cue identifiers", () => {
    const vtt = "WEBVTT\nKind: captions\n\nSTYLE\n::cue { color: green; }\n\nNOTE ignore this\nnot spoken\n\nintro\n00:01.000 --> 00:02.500 align:start\n<v Narrator>Xin chào &amp; cảm ơn</v>\n\nREGION\nid:top\n\nending\n00:03.000 --> 00:04.000\nHẹn gặp lại";
    expect(transcriptFromText(vtt, "voice.vtt")).toBe("Xin chào & cảm ơn Hẹn gặp lại");
  });
  it("accepts empty files and respects the engine's text limit", () => {
    expect(transcriptFromText("", "empty.srt")).toBe("");
    expect(transcriptFromText("a".repeat(TRANSCRIPT_MAX + 1), "long.txt")).toHaveLength(TRANSCRIPT_MAX);
  });
});
