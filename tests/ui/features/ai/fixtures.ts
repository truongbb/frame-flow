import type { AIConnection, AIRun } from "@/features/ai/ai-api";

export function connection(overrides: Partial<AIConnection> = {}): AIConnection {
  return {
    id: "connection-1", label: "Gemini", provider: "gemini", protocol: "gemini_native",
    base_url: "https://generativelanguage.googleapis.com/v1beta", model: "gemini-test",
    timeout_s: 60, revision: 1, key_present: false, capabilities: {},
    probe_status: "untested", updated_at: "2026-12-18T00:00:00Z", ...overrides,
  };
}

export function aiRun(overrides: Partial<AIRun> = {}): AIRun {
  return {
    id: "run-1", source_id: "src-1", connection_id: "connection-1", mode: "manual_tab", state: "queued", step: "queued",
    turn_count: 0, repair_count: 0, max_turns: 20, max_repairs: 3, error_detail: null, issues: [], changes: [], usage: {},
    created_at: "2026-12-18T00:00:00Z", updated_at: "2026-12-18T00:00:00Z", ...overrides,
  };
}
