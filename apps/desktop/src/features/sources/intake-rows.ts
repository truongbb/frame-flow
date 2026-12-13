import type { IntakeItem } from "@/lib/api/types";
import { VIDEO_EXTENSIONS } from "@/lib/native";

export interface IntakeRow { id: string; kind: "url" | "file"; value: string; error: string | null }
export const MAX_INPUTS = 500;
const HOSTS = ["bilibili.com", "b23.tv", "douyin.com", "iesdouyin.com"];
const SUBDOMAIN_OK = new Set(["bilibili.com", "douyin.com", "iesdouyin.com"]);

export function parseUrlLines(text: string): string[] { return text.split(/\s+/).map((s) => s.trim()).filter(Boolean); }

function urlError(value: string): string | null {
  let url: URL;
  try { url = new URL(value); } catch { return "Only Bilibili or Douyin links are supported"; }
  if (url.protocol !== "http:" && url.protocol !== "https:") return "Only Bilibili or Douyin links are supported";
  const host = url.hostname.toLowerCase();
  const ok = HOSTS.some((h) => host === h || (SUBDOMAIN_OK.has(h) && host.endsWith(`.${h}`)));
  return ok ? null : "Only Bilibili or Douyin links are supported";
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
