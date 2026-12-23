import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { screen } from "@testing-library/react";
import { beforeEach, expect, it } from "vitest";
import { useLocale } from "@/i18n";
import { renderWithLocale } from "../support/render-with-locale";

beforeEach(() => localStorage.clear());
function Switch() { const { setLocale } = useLocale(); return <button type="button" className="x" onClick={() => setLocale("en")}>{"en"}</button>; }
it("keeps <html lang> equal to the active locale", async () => {
  const { user } = renderWithLocale(<Switch />, { locale: "vi" });
  expect(document.documentElement.lang).toBe("vi");
  await user.click(screen.getByRole("button"));
  expect(document.documentElement.lang).toBe("en");
});
it("index.html defaults to the default locale", () => {
  expect(readFileSync(resolve(process.cwd(), "index.html"), "utf8")).toMatch(/<html lang="vi">/);
});
