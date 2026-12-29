import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { createAppRouter } from "@/app/router";
import { RouterProvider } from "react-router";
import { LocaleProvider } from "@/i18n";
import { BridgeProvider } from "@/app/providers";
import { useConnectionStore } from "@/lib/connection-store";
import { createMockApi } from "../../support/mock-api";
import { createFakeNative } from "../../support/fake-native";

describe("recap route", () => {
  it("keeps the route hidden when the capability is disabled", async () => {
    const api = createMockApi().on("GET", "/capabilities", { ai_recap_studio: false });
    useConnectionStore.setState({ sidecar: { state: "ready", port: 5000 }, api, generation: 1, connection: null });
    const router = createAppRouter({ memory: { initialEntries: ["/projects/p1/recap/r1"] } });
    render(<BridgeProvider native={createFakeNative()}><LocaleProvider initialLocale="en"><RouterProvider router={router} /></LocaleProvider></BridgeProvider>);
    await waitFor(() => expect(screen.queryByTestId("recap-studio")).not.toBeInTheDocument());
  });
});
