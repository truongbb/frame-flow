import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createContext, useContext, useState, type ReactElement, type ReactNode } from "react";
import { BridgeProvider, type NativeBridge } from "@/app/providers";
import { createMemoryRouter, RouterProvider } from "react-router";
import { LocaleProvider, type Locale } from "@/i18n";
import { useConnectionStore } from "@/lib/connection-store";
import type { MockApi } from "./mock-api";
import { createFakeNative } from "./fake-native";

const CurrentUiContext = createContext<ReactNode>(null);
function CurrentUi() { return <>{useContext(CurrentUiContext)}</>; }

/** Renders a component with a connected API (no sidecar gate, no sync engine) inside a memory data router. */
export function renderWithApi(ui: ReactElement, api: MockApi, native: NativeBridge = createFakeNative(), opts: { locale?: Locale; route?: string } = {}) {
  useConnectionStore.setState({
    sidecar: { state: "ready", port: 5000 }, api, generation: 1,
    connection: { base_url: "http://127.0.0.1:5000", ws_url: "ws://127.0.0.1:5000/events", token: "tok", state: { state: "ready", port: 5000 } },
  });
  const user = userEvent.setup();
  // The router is created once per mount and reads the latest `children` from context, so `rerender(ui)` keeps
  // router state (location, blockers) instead of rebuilding the router.
  function Wrapper({ children }: { children: ReactNode }) {
    const [router] = useState(() => createMemoryRouter([{ path: "*", element: <CurrentUi /> }], { initialEntries: [opts.route ?? "/"] }));
    return (
      <BridgeProvider native={native}>
        <LocaleProvider initialLocale={opts.locale ?? "en"}>
          <CurrentUiContext.Provider value={children}><RouterProvider router={router} /></CurrentUiContext.Provider>
        </LocaleProvider>
      </BridgeProvider>
    );
  }
  return { ...render(ui, { wrapper: Wrapper }), user };
}
