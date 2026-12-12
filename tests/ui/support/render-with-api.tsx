import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement, ReactNode } from "react";
import { BridgeProvider, type NativeBridge } from "@/app/providers";
import { MemoryRouter } from "react-router";
import { useConnectionStore } from "@/lib/connection-store";
import type { MockApi } from "./mock-api";
import { createFakeNative } from "./fake-native";

/** Renders a component with a connected API (no sidecar gate, no sync engine). */
export function renderWithApi(ui: ReactElement, api: MockApi, native: NativeBridge = createFakeNative()) {
  useConnectionStore.setState({
    sidecar: { state: "ready", port: 5000 }, api, generation: 1,
    connection: { base_url: "http://127.0.0.1:5000", ws_url: "ws://127.0.0.1:5000/events", token: "tok", state: { state: "ready", port: 5000 } },
  });
  const user = userEvent.setup();
  const wrapper = ({ children }: { children: ReactNode }) => <BridgeProvider native={native}><MemoryRouter>{children}</MemoryRouter></BridgeProvider>;
  return { ...render(ui, { wrapper }), user };
}
