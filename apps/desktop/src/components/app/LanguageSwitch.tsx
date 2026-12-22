import { useId } from "react";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { useLocale, useT, type Locale, type MessageKey } from "@/i18n";

const LOCALES: ReadonlyArray<{ value: Locale; label: MessageKey }> = [
  { value: "vi", label: "settings.languages.vi" },
  { value: "en", label: "settings.languages.en" },
];

/** Interface language choice bound to the locale store; items are named by their endonyms. */
export function LanguageSwitch({ id: groupId, "aria-describedby": describedBy }: { id?: string; "aria-describedby"?: string } = {}) {
  const t = useT();
  const { locale, setLocale } = useLocale();
  const id = useId();
  return (
    <RadioGroup
      data-slot="language-switch"
      id={groupId}
      aria-describedby={describedBy}
      aria-label={t("settings.general.language")}
      value={locale}
      onValueChange={(value) => setLocale(value as Locale)}
      className="flex flex-wrap gap-4"
    >
      {LOCALES.map(({ value, label }) => (
        <div key={value} className="inline-flex items-center gap-2">
          <RadioGroupItem id={`${id}-${value}`} value={value} lang={value} />
          <label htmlFor={`${id}-${value}`} lang={value} className="text-base text-text">{t(label)}</label>
        </div>
      ))}
    </RadioGroup>
  );
}
