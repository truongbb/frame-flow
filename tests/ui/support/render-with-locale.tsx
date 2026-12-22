import type { ReactElement } from "react";
import { render, type RenderResult } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { LocaleProvider, type Locale } from "@/i18n";

type UserEvent = ReturnType<typeof userEvent.setup>;

/** Renders `ui` inside a LocaleProvider (default test locale `en`). */
export function renderWithLocale(ui: ReactElement, { locale = "en" }: { locale?: Locale } = {}): RenderResult & { user: UserEvent } {
  const user = userEvent.setup();
  return { ...render(<LocaleProvider initialLocale={locale}>{ui}</LocaleProvider>), user };
}
