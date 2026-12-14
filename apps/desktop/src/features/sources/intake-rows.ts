import type { IntakeItem } from "@/lib/api/types";
import { VIDEO_EXTENSIONS } from "@/lib/native";

export interface IntakeRow { id: string; kind: "url" | "file"; value: string; error: string | null }
export const MAX_INPUTS = 500;
// Mirrors the engine's parsers (media/sources: bilibili, douyin, rednote); the engine stays authoritative.
const HOSTS = ["bilibili.com", "b23.tv", "douyin.com", "iesdouyin.com", "xhslink.com", "xiaohongshu.com", "rednote.com"];
const SUBDOMAIN_OK = new Set(["bilibili.com", "douyin.com", "iesdouyin.com", "xhslink.com", "xiaohongshu.com", "rednote.com"]);
const UNSUPPORTED = "Only Bilibili, Douyin or RedNote links are supported";
// Share text from the apps wraps the link in other words ("… http://xhslink.com/o/… 复制本条信息…").
const LINK = /https?:\/\/[^\s，。！？、；：“”‘’（）【】《》]+/gi;

/** One entry per link found; a line without any link is kept whole so it is reported. */
export function parseUrlLines(text: string): string[] {
  return text.split(/\r?\n/).flatMap((line) => {
    const trimmed = line.trim();
    if (!trimmed) return [];
    const links = trimmed.match(LINK);
    return links ?? trimmed.split(/\s+/);
  });
}

function urlError(value: string): string | null {
  let url: URL;
  try { url = new URL(value); } catch { return UNSUPPORTED; }
  if (url.protocol !== "http:" && url.protocol !== "https:") return UNSUPPORTED;
  const host = url.hostname.toLowerCase();
  const ok = HOSTS.some((h) => host === h || (SUBDOMAIN_OK.has(h) && host.endsWith(`.${h}`)));
  return ok ? null : UNSUPPORTED;
}
function fileError(value: string): string | null {
  const ext = value.split(".").pop()?.toLowerCase() ?? "";
  return value.includes(".") && (VIDEO_EXTENSIONS as readonly string[]).includes(ext) ? null : "Unsupported file type";
}
/** Advisory per-row validation; M2 parse_source_input stays authoritative. */
export function validateRows(rows: IntakeRow[]): IntakeRow[] {
  const first = new Map<string, number>();
  return rows.map((r, i) => {
    const value = r.value.trim();
    let error = r.kind === "url" ? urlError(value) : fileError(value);
    const key = `${r.kind}\u0000${value}`;
    if (!error && first.has(key)) error = `Duplicate of row ${first.get(key)! + 1}`;
    if (!first.has(key)) first.set(key, i);
    if (!error && i >= MAX_INPUTS) error = `At most ${MAX_INPUTS} inputs per batch`;
    return { ...r, error };
  });
}
export function intakeOutcomeLabel(item: IntakeItem): string {
  if (item.outcome === "created") return "Added";
  if (item.outcome === "duplicate") return item.existing_source_id ? "Already in this project" : "Duplicate in this batch";
  return item.message ?? item.error_code ?? "Rejected";
}
