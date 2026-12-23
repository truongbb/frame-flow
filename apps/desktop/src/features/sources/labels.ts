import type { Platform } from "@/lib/api/types";
import { translate } from "@/i18n";

/** Platform brand names are data, not copy; only a local file has a translated name. */
const PLATFORM_BRAND: Record<Exclude<Platform, "local">, string> = { bilibili: "Bilibili", douyin: "Douyin", rednote: "RedNote" };

export function platformLabel(platform: Platform): string {
  return platform === "local" ? translate("batch.card.localFile") : PLATFORM_BRAND[platform];
}
