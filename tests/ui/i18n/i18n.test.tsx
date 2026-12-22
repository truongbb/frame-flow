import { act, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi as mock } from "vitest";
import { LocaleProvider, getLocale, hasMessage, readStoredLocale, setActiveLocale, translate, useLocale, useT } from "@/i18n";

function Probe() {
  const t = useT(); const { setLocale } = useLocale();
  return <><h1>{t("nav.projects")}</h1><button type="button" onClick={() => setLocale("vi")}>{t("settings.languages.vi")}</button></>;
}
beforeEach(() => localStorage.clear());

it("defaults to vi and ignores corrupt or unreadable storage", () => {
  expect(readStoredLocale()).toBe("vi");
  localStorage.setItem("frameflow.locale", "fr"); expect(readStoredLocale()).toBe("vi");
  localStorage.setItem("frameflow.locale", "en"); expect(readStoredLocale()).toBe("en");
  mock.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("denied"); });
  expect(readStoredLocale()).toBe("vi");
});
it("renders in the provider's initial locale, switches without a restart, persists and syncs <html lang>", async () => {
  render(<LocaleProvider initialLocale="en"><Probe /></LocaleProvider>);
  expect(screen.getByRole("heading")).toHaveTextContent("Projects");
  expect(document.documentElement.lang).toBe("en");
  await act(async () => screen.getByRole("button").click());
  expect(screen.getByRole("heading")).toHaveTextContent("Dự án");
  expect(localStorage.getItem("frameflow.locale")).toBe("vi");
  expect(document.documentElement.lang).toBe("vi");
});
it("translate() outside React follows the store; params interpolate; missing params stay visible", () => {
  setActiveLocale("en");
  expect(getLocale()).toBe("en");
  expect(translate("nav.collapseMenu", { label: "Projects" })).toBe("Collapse Projects menu");
  expect(translate("nav.collapseMenu")).toContain("{label}");
  expect(hasMessage("nav.projects")).toBe(true);
  expect(hasMessage("nav.nope")).toBe(false);
});
