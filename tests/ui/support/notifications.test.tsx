import { expect, it } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { notify, ToastViewport } from "@/lib/ui/notifications";
import { renderWithLocale } from "./render-with-locale";

it("shows each notification once with a translated close control and removes only that toast", async () => {
  const { user } = renderWithLocale(<ToastViewport />);
  act(() => { notify("Unable to generate the voice", "error"); notify("Unable to generate the voice", "error"); notify("Setup saved", "success"); });
  expect(await screen.findAllByText("Unable to generate the voice")).toHaveLength(1);
  const region = screen.getByRole("region", { name: /Notifications/ });
  const toast = within(region).getByText("Unable to generate the voice").closest("li")!;
  await user.click(within(toast).getByRole("button", { name: "Dismiss notification" }));
  await waitFor(() => expect(screen.queryByText("Unable to generate the voice")).toBeNull());
  expect(screen.getByText("Setup saved")).toBeVisible();
});
