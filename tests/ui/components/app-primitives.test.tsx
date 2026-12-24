import { FieldPair } from "@/components/app/FieldPair";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Icons } from "@/components/app/icons";
import { IconButton } from "@/components/app/IconButton";
import { Field } from "@/components/app/Field";
import { ConfirmLeaveDialog } from "@/components/app/ConfirmLeaveDialog";
import { LanguageSwitch } from "@/components/app/LanguageSwitch";
import { ThemeSwitch } from "@/components/app/ThemeSwitch";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Section } from "@/components/app/Section";
import { useTheme } from "@/lib/theme";
import { LocaleProvider } from "@/i18n";
import { renderWithLocale } from "../support/render-with-locale";

describe("IconButton", () => {
  it("shows extra tooltip detail while the accessible name stays the label", async () => {
    const { user } = renderWithLocale(<IconButton icon={Icons.warning} label="Two issues" tooltip={<ul><li>FFmpeg missing</li><li>Model missing</li></ul>} />);
    const button = screen.getByRole("button", { name: "Two issues" });
    await user.hover(button);
    expect(await screen.findByRole("tooltip")).toHaveTextContent("FFmpeg missing");
    expect(screen.getByRole("tooltip")).toHaveTextContent("Model missing");
  });
  it("translates a key label into aria-label and tooltip, and exposes pressed and shortcut", async () => {
    const { user } = renderWithLocale(<IconButton icon={Icons.save} label="common.save" pressed shortcut="Mod+S" />);
    const btn = screen.getByRole("button", { name: "Save" });
    expect(btn).toHaveAttribute("aria-pressed", "true");
    expect(btn).toHaveAttribute("aria-keyshortcuts", "Mod+S");
    await user.tab();
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Save");
  });
  it("uses an already-translated string as-is and stays named when disabled", () => {
    renderWithLocale(<IconButton icon={Icons.close} label="Đóng bảng" disabled />);
    expect(screen.getByRole("button", { name: "Đóng bảng" })).toBeDisabled();
  });
  it("shows why an opted-in button is disabled, on hover and on keyboard focus", async () => {
    const { user } = renderWithLocale(<IconButton icon={Icons.save} label="common.save" disabled disabledReason="Draw the subtitle box first" />);
    const button = screen.getByRole("button", { name: "Save" });
    expect(button).toBeDisabled();
    // A disabled button takes no pointer events or focus, so its wrapper is the tooltip trigger.
    const trigger = button.parentElement!;
    await user.hover(trigger);
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Draw the subtitle box first");
    await user.unhover(trigger);
    await user.tab();
    expect(trigger).toHaveFocus();
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Draw the subtitle box first");
  });
  it("keeps the same button and drops the reason when an opted-in button is enabled", async () => {
    const view = renderWithLocale(<IconButton icon={Icons.save} label="common.save" disabled disabledReason="Draw the subtitle box first" />);
    const button = screen.getByRole("button", { name: "Save" });
    view.rerender(<LocaleProvider initialLocale="en"><IconButton icon={Icons.save} label="common.save" disabledReason={null} /></LocaleProvider>);
    expect(screen.getByRole("button", { name: "Save" })).toBe(button);
    expect(button).toBeEnabled();
    expect(button.parentElement).not.toHaveAttribute("tabindex");
    await view.user.hover(button);
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Save");
    expect(screen.getByRole("tooltip")).not.toHaveTextContent("Draw the subtitle box first");
  });
  it("keeps today's DOM for a plain disabled button: no wrapper and no tab stop", async () => {
    const { container, user } = renderWithLocale(<IconButton icon={Icons.close} label="Đóng bảng" disabled />);
    const button = screen.getByRole("button", { name: "Đóng bảng" });
    expect(button.parentElement).toBe(container);
    await user.tab();
    expect(document.body).toHaveFocus();
  });
  it("renders in Vietnamese when the locale is vi", () => {
    renderWithLocale(<IconButton icon={Icons.more} label="common.more" />, { locale: "vi" });
    expect(screen.getByRole("button")).not.toHaveAccessibleName("More");
  });
});
it("IconButton has a destructive look for deletes", () => {
  renderWithLocale(<IconButton icon={Icons.delete} label="Remove" variant="destructive" />);
  expect(screen.getByRole("button", { name: "Remove" })).toHaveAttribute("data-variant", "destructive");
});
it("Field shows an extra beside the label without adding it to the control's name", () => {
  renderWithLocale(<Field label="Engine" htmlFor="e" labelExtra={<span>{"Ready"}</span>}><input id="e" /></Field>);
  expect(screen.getByLabelText("Engine")).toHaveAccessibleName("Engine");
  expect(screen.getByText("Engine").parentElement).toContainElement(screen.getByText("Ready"));
});
it("Field puts the label above the control and lists every error", () => {
  renderWithLocale(<Field label="Name" htmlFor="n" error={["Required", "Too short"]}><input id="n" /></Field>);
  expect(screen.getByLabelText("Name")).toBeInTheDocument();
  expect(screen.getAllByRole("alert").map((e) => e.textContent)).toEqual(["Required", "Too short"]);
});
describe("ConfirmLeaveDialog", () => {
  it("offers Stay, Discard, Save and leave, wired to callbacks", async () => {
    const cb = { onSaveAndLeave: vi.fn(), onDiscard: vi.fn(), onStay: vi.fn() };
    const { user } = renderWithLocale(<ConfirmLeaveDialog open saving={false} {...cb} />);
    expect(screen.getByRole("alertdialog", { name: "Unsaved changes" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Save and leave" })); expect(cb.onSaveAndLeave).toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Discard" })); expect(cb.onDiscard).toHaveBeenCalled();
    await user.keyboard("{Escape}"); expect(cb.onStay).toHaveBeenCalled();
  });
  it("disables every choice while saving and uses close wording for a window close", () => {
    renderWithLocale(<ConfirmLeaveDialog open saving intent="close" onSaveAndLeave={vi.fn()} onDiscard={vi.fn()} onStay={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Save and close" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Discard and close" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Stay" })).toBeDisabled();
  });
});
it("LanguageSwitch switches and persists the locale", async () => {
  const { user } = renderWithLocale(<LanguageSwitch />);
  await user.click(screen.getByRole("radio", { name: "Tiếng Việt" }));
  expect(localStorage.getItem("frameflow.locale")).toBe("vi");
  expect(screen.getByRole("radio", { name: "Tiếng Việt" })).toBeChecked();
});
it("every icon in the map is a renderable component", () => {
  for (const [name, Icon] of Object.entries(Icons)) {
    expect(Icon, name).toBeTruthy();
    const { container, unmount } = render(<Icon />);
    expect(container.querySelector("svg"), name).not.toBeNull();
    unmount();
  }
});
describe("ConfirmLeaveDialog callbacks", () => {
  it("does not call onStay when Save or Discard is chosen", async () => {
    const cb = { onSaveAndLeave: vi.fn(), onDiscard: vi.fn(), onStay: vi.fn() };
    const { user } = renderWithLocale(<ConfirmLeaveDialog open saving={false} {...cb} />);
    await user.click(screen.getByRole("button", { name: "Save and leave" }));
    await user.click(screen.getByRole("button", { name: "Discard" }));
    expect(cb.onStay).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Stay" }));
    expect(cb.onStay).toHaveBeenCalledTimes(1);
  });
  it("ignores Escape while saving and marks Save busy", async () => {
    const onStay = vi.fn();
    const { user } = renderWithLocale(<ConfirmLeaveDialog open saving onSaveAndLeave={vi.fn()} onDiscard={vi.fn()} onStay={onStay} />);
    expect(screen.getByRole("button", { name: "Save and leave" })).toHaveAttribute("aria-busy", "true");
    await user.keyboard("{Escape}");
    expect(onStay).not.toHaveBeenCalled();
    expect(screen.getByRole("alertdialog")).toBeVisible();
  });
});
describe("ThemeSwitch", () => {
  it.each(["icons", "labeled"] as const)("%s variant names the group and items and sets the theme", async (variant) => {
    useTheme.setState({ choice: "system" });
    const { user } = renderWithLocale(<ThemeSwitch variant={variant} />);
    expect(screen.getByRole("radiogroup", { name: "Appearance" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Match system" })).toBeChecked();
    await user.click(screen.getByRole("radio", { name: "Dark" }));
    expect(useTheme.getState().choice).toBe("dark");
    expect(screen.getByRole("radio", { name: "Dark" })).toBeChecked();
    // The icons variant puts each item inside a TooltipTrigger, which overwrites data-state; the selected look must key on aria-checked.
    const dark = screen.getByRole("radio", { name: "Dark" });
    expect(dark).toHaveAttribute("aria-checked", "true");
    expect(dark.className).toMatch(/(^|\s)aria-checked:bg-surface(\s|$)/);
    expect(dark.className).not.toMatch(/data-\[state=checked\]/);
    // Items are <button>s: without data-slot the scoped base reset skips them and WebKit paints its default button background.
    for (const r of screen.getAllByRole("radio")) expect(r).toHaveAttribute("data-slot", "theme-switch-item");
    expect(document.documentElement.dataset.theme).toBe("dark");
    useTheme.getState().setChoice("system");
  });
});
it("Section is named by its heading and StatusBadge marks its own slot", () => {
  renderWithLocale(<><Section title="Output"><p /></Section><StatusBadge tone="ok">{"1"}</StatusBadge></>);
  expect(screen.getByRole("region", { name: "Output" })).toHaveAttribute("data-slot", "section");
  expect(screen.getByText("1")).toHaveAttribute("data-slot", "status-badge");
});

describe("Field notes block", () => {
  // jsdom has no layout: this pins the block WebKit needs to size a FieldPair's shared rows.
  it("is there without help or errors, and a pair keeps it displayed", () => {
    const { container } = render(<FieldPair><Field label="A" htmlFor="a"><input id="a" /></Field></FieldPair>);
    const notes = container.querySelector("[data-slot=field] > [data-slot=field-notes]");
    expect(notes).toBeEmptyDOMElement();
    expect(notes).toHaveClass("empty:hidden");
    expect(container.querySelector("[data-slot=field-pair]")).toHaveClass("[&_[data-slot=field-notes]]:flex!");
  });
});
