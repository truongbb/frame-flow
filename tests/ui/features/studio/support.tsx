import { screen, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import type { NativeBridge } from "@/app/providers";
import type { StudioPanel } from "@/app/paths";
import type { Locale } from "@/i18n";
import type { EditorState, SetupStatus, SourceDetail } from "@/lib/api/types";
import { renderApp } from "../../support/render-app";
import { createMockApi, type MockApi } from "../../support/mock-api";
import { fx, merge, type DeepPartial } from "../../support/fixtures";
import { AI_CONNECTIONS } from "@/features/ai/ai-api";
import { connection } from "../ai/fixtures";
import { fixtureEditorState, fixturePlayablePreview, fixturePreview } from "../editor/fixtures";

/** The engine as the studio at `/projects/p1/sources/s1` sees it: project p1, source s1 (editor revision 4) and empty settings lists. */
export function studioApi(o: {
  setupStatus?: SetupStatus; preview?: "none" | "playable"; editor?: Partial<EditorState>; detail?: DeepPartial<SourceDetail>;
} = {}): MockApi {
  const editor = fixtureEditorState({ source_id: "s1", project_id: "p1", editor_revision: 4, active_extraction_id: null, ...o.editor });
  const detail = fx.sourceDetail(merge<DeepPartial<SourceDetail>>(
    { source: { id: "s1" }, setup_status: o.setupStatus ?? "needs_setup", extraction_config: null }, o.detail));
  return createMockApi()
    .on("GET", "/projects/p1", fx.project())
    .on("GET", "/sources/s1", detail)
    .on("GET", "/sources/s1/editor", editor)
    .on("GET", "/sources/s1/preview", o.preview === "playable" ? fixturePlayablePreview(editor) : fixturePreview(editor))
    .on("GET", "/models", { models: [] })
    .on("GET", "/presets", [])
    .on("GET", "/voices", [])
    .on("GET", "/settings/providers", fx.providers())
    .on("GET", "/settings/workflow", { default_mode: "manual", ai_connection_id: "connection-1", max_turns: 40, max_repairs: 5 })
    .on("GET", AI_CONNECTIONS, { connections: [connection({ key_present: true })] })
    .on("GET", "/voice-engines", { engines: [] })
    .on("GET", "/sources/s1/ai-runs", { runs: [] });
}

/** The requests that change the video. The stage's subtitle preview is a POST too, sent a moment after typing: not one of them. */
export const writes = (api: MockApi) => api.calls.filter((c) => c.method !== "GET" && !c.path.endsWith("/preview/ass"));

/** Opens the studio for p1/s1, optionally on one panel (`?panel=`). */
export function renderStudio(o: { api: MockApi; panel?: StudioPanel; locale?: Locale; native?: NativeBridge }): ReturnType<typeof renderApp> {
  const route = `/projects/p1/sources/s1${o.panel ? `?panel=${o.panel}` : ""}`;
  return renderApp({ route, api: o.api, locale: o.locale, native: o.native });
}

/** Opens the top bar's Export menu and returns the queries over its items. */
export async function openExport(user: UserEvent) {
  await user.click(await screen.findByRole("button", { name: "Export" }));
  return within(await screen.findByRole("menu"));
}
