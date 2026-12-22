import { screen, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { renderWithLocale } from "../support/render-with-locale";

it("Dialog traps focus and returns it to the trigger on Escape", async () => {
  const { user } = renderWithLocale(<Dialog><DialogTrigger asChild><Button>Open</Button></DialogTrigger>
    <DialogContent><DialogTitle>Title</DialogTitle><DialogDescription>Body</DialogDescription><input aria-label="Name" /></DialogContent></Dialog>);
  await user.click(screen.getByRole("button", { name: "Open" }));
  const dialog = await screen.findByRole("dialog", { name: "Title" });
  expect(dialog).toContainElement(document.activeElement as HTMLElement);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(screen.getByRole("button", { name: "Open" })).toHaveFocus();
});
it("Tooltip opens on keyboard focus", async () => {
  const { user } = renderWithLocale(<Tooltip><TooltipTrigger asChild><Button>Hover</Button></TooltipTrigger><TooltipContent>Hint text</TooltipContent></Tooltip>);
  await user.tab();
  expect(await screen.findByRole("tooltip")).toHaveTextContent("Hint text");
});
it("DropdownMenu activates an item", async () => {
  let picked = "";
  const { user } = renderWithLocale(<DropdownMenu><DropdownMenuTrigger asChild><Button>Menu</Button></DropdownMenuTrigger>
    <DropdownMenuContent><DropdownMenuItem onSelect={() => { picked = "a"; }}>Apply preset</DropdownMenuItem></DropdownMenuContent></DropdownMenu>);
  await user.click(screen.getByRole("button", { name: "Menu" }));
  await user.click(await screen.findByRole("menuitem", { name: "Apply preset" }));
  expect(picked).toBe("a");
});
