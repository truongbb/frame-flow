import type { Platform } from "@/lib/api/types";
import { translate } from "@/i18n";

/** Platform brand names are data, not copy; only a local file has a translated name. */
const PLATFORM_BRAND: Record<Exclude<Platform, "local">, string> = { bilibili: "Bilibili", douyin: "Douyin", rednote: "RedNote",
  tiktok: "TikTok", facebook: "Facebook", youtube: "YouTube" };

/** The platform's display name; a platform the app does not know is shown as received. */
export function platformLabel(platform: Platform): string {
  if (platform === "local") return translate("batch.card.localFile");
  return Object.hasOwn(PLATFORM_BRAND, platform) ? PLATFORM_BRAND[platform] : platform;
}
