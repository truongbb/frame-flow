import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { LocaleProvider } from "@/i18n";
import { createRecapStore } from "@/features/recap/recap-store";
import { ImportPanel } from "@/features/recap/ImportPanel";
import { ScriptPanel } from "@/features/recap/ScriptPanel";

describe("recap panels", () => {
  it("shows independent import rows and keeps narration behind script approval", () => {
    const store = createRecapStore("p1", "r1");
    store.setState({ items: [
      { id: "i1", recap_project_id: "r1", ordinal: 1, status: "failed", revision: 1, error_message: "bad url" },
      { id: "i2", recap_project_id: "r1", ordinal: 2, status: "queued", revision: 1 },
    ] });
    render(<LocaleProvider initialLocale="en"><ImportPanel store={store} /></LocaleProvider>);
    expect(screen.getByText("bad url")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Understand" })).toHaveLength(2);
  });
  it("requires a script before the script panel can approve", () => {
    const store = createRecapStore("p1", "r1");
    store.setState({ items: [{ id: "i1", recap_project_id: "r1", ordinal: 1, status: "queued", revision: 1 }], selectedItemId: "i1" });
    render(<LocaleProvider initialLocale="en"><ScriptPanel store={store} /></LocaleProvider>);
    expect(screen.getByRole("button", { name: "Generate script" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve script" })).not.toBeInTheDocument();
  });
});
