import { getLocale, hasMessage, translate } from "@/i18n";
import { engineText } from "@/i18n/engine";
import type { IntakeItem } from "@/lib/api/types";
import { VIDEO_EXTENSIONS } from "@/lib/native";

export interface IntakeRow { id: string; kind: "url" | "file"; value: string; error: string | null }
export const MAX_INPUTS = 500;
// Mirrors the engine's parsers (media/sources); the engine stays authoritative.
const HOSTS = ["bilibili.com", "b23.tv", "douyin.com", "iesdouyin.com", "xhslink.com", "xiaohongshu.com", "rednote.com",
  "tiktok.com", "facebook.com", "fb.watch", "youtube.com", "youtu.be"];
const SUBDOMAIN_OK = new Set(["bilibili.com", "douyin.com", "iesdouyin.com", "xhslink.com", "xiaohongshu.com", "rednote.com",
  "tiktok.com", "facebook.com", "youtube.com"]);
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
  const unsupported = translate("batch.intake.unsupportedLink");
  try { url = new URL(value); } catch { return unsupported; }
  if (url.protocol !== "http:" && url.protocol !== "https:") return unsupported;
  const host = url.hostname.toLowerCase();
  const ok = HOSTS.some((h) => host === h || (SUBDOMAIN_OK.has(h) && host.endsWith(`.${h}`)));
  return ok ? null : unsupported;
}
function fileError(value: string): string | null {
  const ext = value.split(".").pop()?.toLowerCase() ?? "";
  return value.includes(".") && (VIDEO_EXTENSIONS as readonly string[]).includes(ext) ? null : translate("batch.intake.unsupportedFile");
}
/** Advisory per-row validation; M2 parse_source_input stays authoritative. */
export function validateRows(rows: IntakeRow[]): IntakeRow[] {
  const first = new Map<string, number>();
  return rows.map((r, i) => {
    const value = r.value.trim();
    let error = r.kind === "url" ? urlError(value) : fileError(value);
    const key = `${r.kind}\u0000${value}`;
    if (!error && first.has(key)) error = translate("batch.intake.duplicateOf", { row: first.get(key)! + 1 });
    if (!first.has(key)) first.set(key, i);
    if (!error && i >= MAX_INPUTS) error = translate("batch.intake.tooMany", { max: new Intl.NumberFormat(getLocale()).format(MAX_INPUTS) });
    return { ...r, error };
  });
}
export function intakeOutcomeLabel(item: IntakeItem): string {
  if (item.outcome === "created") return translate("batch.intake.outcomeAdded");
  if (item.outcome === "duplicate") return translate(item.existing_source_id ? "batch.intake.outcomeExisting" : "batch.intake.outcomeDuplicate");
  // Code first, like errorMessage: a known errors.<CODE> is translated; otherwise the engine's text is shown as received.
  const key = `errors.${item.error_code ?? ""}`;
  if (item.error_code && hasMessage(key)) return translate(key);
  return item.message || item.error_code || translate("batch.intake.outcomeRejected");
}
/**
 * The engine's own reason for a rejected item when the label is the translated errors.<CODE> headline and the
 * engine text says more (e.g. "douyin sources are disabled"), like ErrorBanner's engine detail; otherwise null.
 */
export function intakeOutcomeDetail(item: IntakeItem): string | null {
  if (item.outcome !== "rejected" || !item.error_code || !item.message) return null;
  const key = `errors.${item.error_code}`;
  if (!hasMessage(key)) return null;
  return item.message !== translate(key) && item.message !== item.error_code ? engineText(translate, item.message) : null;
}
