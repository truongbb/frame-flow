import type { ApiLike } from "@/lib/api/api-like";
import type { AttentionItem, AttentionResponse } from "./attention-model";

/** Every video, in any project, that waits for the user. App-wide: no project header. */
export function getAttention(api: ApiLike): Promise<AttentionItem[]> {
  return api.get<AttentionResponse>("/attention").then((r) => r.items);
}
