import type { ApiClient } from "./client";

/** The subset of M1's ApiClient that feature code may call. Tests substitute a mock with the same shape. */
export type ApiLike = Pick<ApiClient, "get" | "post" | "put" | "delete" | "postForm" | "putForm" | "getBlob">;
