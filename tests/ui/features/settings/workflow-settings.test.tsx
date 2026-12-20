import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { AI_CONNECTIONS } from "@/features/ai/ai-api";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { connection } from "../ai/fixtures";
import { renderWithApi } from "../../support/render-with-api";
import { settingsApi } from "./settings-support";

const manual = { default_mode: "manual", ai_connection_id: null, max_turns: 40, max_repairs: 5 };

it("requires an AI connection for AI modes and saves the workflow settings", async () => {
  const saved = { default_mode: "ai_auto", ai_connection_id: "c1", max_turns: 40, max_repairs: 5 };
  const api = settingsApi()
    .on("GET", "/settings/workflow", manual)
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] })
    .on("PUT", "/settings/workflow", saved);
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const group = await screen.findByRole("radiogroup", { name: "Chế độ mặc định" });
  expect(group).toBeVisible();
  expect(screen.getByRole("radio", { name: /Manual/ })).toBeChecked();
  await user.click(screen.getByRole("radio", { name: /AI auto/ }));
  const save = screen.getByRole("button", { name: "Save workflow" });
  expect(save).toBeDisabled();
  await user.selectOptions(await screen.findByLabelText("AI connection"), "c1");
  expect(save).toBeEnabled();
  expect(screen.getByLabelText("Lượt tối đa")).toHaveValue(40);
  expect(screen.getByLabelText("Repair tối đa")).toHaveValue(5);
  await user.click(save);
  expect(api.calls.find((c) => c.method === "PUT" && c.path === "/settings/workflow")?.body).toEqual(saved);
});

it("treats a saved connection id that no longer exists as unselected", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", { default_mode: "ai_auto", ai_connection_id: "deleted", max_turns: 40, max_repairs: 5 })
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("AI connection");
  expect(select).toHaveValue("");
  expect(screen.getByRole("button", { name: "Save workflow" })).toBeDisabled();
  await user.selectOptions(select, "c1");
  expect(screen.getByRole("button", { name: "Save workflow" })).toBeEnabled();
});

it("saves manual mode without a connection and disables Save for out-of-range limits", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", { ...manual, max_turns: 10 })
    .on("GET", AI_CONNECTIONS, { connections: [] })
    .on("PUT", "/settings/workflow", manual);
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const turns = await screen.findByLabelText("Lượt tối đa");
  const save = screen.getByRole("button", { name: "Save workflow" });
  expect(save).toBeDisabled();
  await user.clear(turns);
  await user.type(turns, "300");
  expect(save).toBeDisabled();
  await user.clear(turns);
  await user.type(turns, "40");
  expect(save).toBeEnabled();
  await user.click(save);
  expect(api.calls.find((c) => c.method === "PUT")?.body).toEqual(manual);
});

it("puts the mode cards above one row of label → input fields with the help text under its own input", async () => {
  const api = settingsApi()
    .on("GET", "/settings/workflow", { default_mode: "ai_review", ai_connection_id: null, max_turns: 40, max_repairs: 5 })
    .on("GET", AI_CONNECTIONS, { connections: [connection({ id: "c1", label: "Gemini" })] });
  const { user } = renderWithApi(<SettingsPage />, api);
  await user.click(screen.getByRole("button", { name: "Workflow" }));
  const select = await screen.findByLabelText("AI connection");
  const row = select.closest(".workflow-limits")!;
  expect(row).not.toBeNull();
  expect(screen.getByRole("radiogroup", { name: "Chế độ mặc định" }).closest(".workflow-limits")).toBeNull();
  const fields = [select, screen.getByLabelText("Lượt tối đa"), screen.getByLabelText("Repair tối đa")].map((el) => el.closest(".field")!);
  for (const field of fields) {
    expect(field.parentElement).toBe(row);
    expect(field.firstElementChild?.classList.contains("form-label")).toBe(true);
    expect(field.children[1]?.classList.contains("form-input")).toBe(true);
  }
  const help = screen.getByText("Bắt buộc với chế độ AI.");
  expect(help.parentElement).toBe(fields[0]);
  expect(select).toHaveAttribute("aria-describedby", help.id);
});
