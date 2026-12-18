/** Longest transcript the engine accepts for a reference clip. */
export const TRANSCRIPT_MAX = 2000;

const TIMING = /^\s*\d{1,2}:\d{2}(:\d{2})?[.,]\d{1,3}\s*-->\s*\d{1,2}:\d{2}(:\d{2})?[.,]\d{1,3}/;

/**
 * Plain text from a .txt, .srt or .vtt file: cue numbers, timing lines, WEBVTT headers, NOTE blocks and
 * inline tags are dropped, the remaining lines are joined with single spaces.
 */
export function transcriptFromText(raw: string, fileName = ""): string {
  const text = raw.replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n");
  const subtitle = /\.(srt|vtt)$/i.test(fileName) || TIMING.test(text.split("\n").find((l) => l.includes("-->")) ?? "");
  if (!subtitle) return text.replace(/\s+/g, " ").trim().slice(0, TRANSCRIPT_MAX);
  const lines: string[] = [];
  for (const block of text.split(/\n\s*\n/)) {
    const cue = block.split("\n").map((line) => line.trim());
    if (/^(WEBVTT|NOTE|STYLE|REGION)\b/.test(cue[0] ?? "")) continue;
    // SRT numbers and named WebVTT cue identifiers precede the timestamp.
    const timing = cue.findIndex((line) => TIMING.test(line));
    if (timing < 0) continue;
    for (const line of cue.slice(timing + 1)) {
      lines.push(line.replace(/<[^>]+>/g, "").replace(/\{\\[^}]*\}/g, "")
        .replace(/&(amp|lt|gt|nbsp);/g, (_, entity: string) => ({ amp: "&", lt: "<", gt: ">", nbsp: " " })[entity]!));
    }
  }
  return lines.join(" ").replace(/\s+/g, " ").trim().slice(0, TRANSCRIPT_MAX);
}

export async function transcriptFromFile(file: File): Promise<string> {
  return transcriptFromText(await file.text(), file.name);
}
