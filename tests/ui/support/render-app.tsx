import { render, type RenderResult } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AppProviders, type NativeBridge } from "@/app/providers";
import type { Locale } from "@/i18n";
import { SidecarGate } from "@/app/SidecarGate";
import { AppRouter } from "@/app/routes";
import type { SidecarConnection } from "@/lib/sidecar";
import { createMockApi, type MockApi } from "./mock-api";
import { createFakeEvents } from "./fake-events";
import { createFakeSidecar } from "./fake-sidecar";
import { createFakeNative } from "./fake-native";

type UserEvent = ReturnType<typeof userEvent.setup>;
export interface RenderAppOptions {
  onboarding?: boolean;
  route: string;
  api?: MockApi | ((conn: Pick<SidecarConnection, "base_url" | "token">) => MockApi);
  sidecar?: ReturnType<typeof createFakeSidecar>;
  events?: ReturnType<typeof createFakeEvents>;
  native?: NativeBridge;
  pollIntervalMs?: number;
  userOptions?: Parameters<typeof userEvent.setup>[0];
  locale?: Locale;
}
export function renderApp(opts: RenderAppOptions): RenderResult & { user: UserEvent; location(): string; events: ReturnType<typeof createFakeEvents> } {
  if (opts.onboarding) localStorage.removeItem("frameflow.model-onboarding.v1");
  else localStorage.setItem("frameflow.model-onboarding.v1", "seen");
  const api = opts.api ?? createMockApi();
  const createApi = typeof api === "function" ? api : () => api;
  const sidecar = opts.sidecar ?? createFakeSidecar({ state: "ready", port: 5000 });
  const events = opts.events ?? createFakeEvents({ autoAuthenticate: true });
  const native = opts.native ?? createFakeNative();
  let location = opts.route;
  const user = userEvent.setup(opts.userOptions);
  const result = render(
    <AppProviders sidecar={sidecar} createApi={createApi} connectEvents={events.connect} native={native} pollIntervalMs={opts.pollIntervalMs} locale={opts.locale ?? "en"}>
      <SidecarGate><AppRouter router="memory" initialEntries={[opts.route]} onLocationChange={(path) => { location = path; }} /></SidecarGate>
    </AppProviders>,
  );
  return { ...result, user, location: () => location, events };
}
