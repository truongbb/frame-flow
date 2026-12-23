import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Checkbox } from "@/components/ui/checkbox";
import { renderWithLocale } from "../support/render-with-locale";

it.each([["sm", "h-7"], ["default", "h-8"], ["lg", "h-9"]] as const)("Button size %s is %s", (size, cls) => {
  renderWithLocale(<Button size={size}>x</Button>);
  expect(screen.getByRole("button")).toHaveClass(cls);
});
it("Select opens and picks with the pointer in jsdom (polyfills in place)", async () => {
  const { user } = renderWithLocale(<Select defaultValue="a"><SelectTrigger aria-label="Pick"><SelectValue /></SelectTrigger>
    <SelectContent><SelectItem value="a">Alpha</SelectItem><SelectItem value="b">Beta</SelectItem></SelectContent></Select>);
  await user.click(screen.getByRole("combobox", { name: "Pick" }));
  await user.click(await screen.findByRole("option", { name: "Beta" }));
  expect(screen.getByRole("combobox", { name: "Pick" })).toHaveTextContent("Beta");
});
it("Slider moves with the keyboard", async () => {
  const { user } = renderWithLocale(<Slider aria-label="Volume" defaultValue={[50]} max={100} step={1} />);
  screen.getByRole("slider").focus();
  await user.keyboard("{ArrowRight}");
  expect(screen.getByRole("slider")).toHaveAttribute("aria-valuenow", "51");
});
it("Checkbox toggles", async () => {
  const { user } = renderWithLocale(<Checkbox aria-label="Agree" />);
  await user.click(screen.getByRole("checkbox", { name: "Agree" }));
  expect(screen.getByRole("checkbox", { name: "Agree" })).toBeChecked();
});

it("Slider exposes its accessible name on the thumb (the element with role slider)", () => {
  renderWithLocale(<Slider aria-label="Original volume" defaultValue={[40]} max={100} />);
  expect(screen.getByRole("slider", { name: "Original volume" })).toHaveAttribute("aria-valuenow", "40");
});
it("Slider with a range names each thumb", () => {
  renderWithLocale(<Slider aria-label="Trim" defaultValue={[10, 90]} max={100} />);
  expect(screen.getAllByRole("slider", { name: "Trim" })).toHaveLength(2);
});
