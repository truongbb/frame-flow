import { expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { notify, ToastViewport } from "@/lib/ui/notifications";

it("shows an error notification with a close control and removes only that toast", async () => {
  notify("Unable to generate the voice", "error");
  notify("Setup saved", "success");
  render(<ToastViewport />);
  const user = userEvent.setup();
  const error = screen.getAllByRole("status").find((item) => item.textContent?.includes("Unable to generate"))!;
  await user.click(within(error).getByRole("button", { name: "Dismiss notification" }));
  expect(screen.queryByText("Unable to generate the voice")).toBeNull();
  expect(screen.getByText("Setup saved")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Dismiss notification" }));
});
