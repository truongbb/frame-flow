import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { LanguageSwitch } from "@/components/app/LanguageSwitch";
import { Section } from "@/components/app/Section";
import { ThemeSwitch } from "@/components/app/ThemeSwitch";
import { useT } from "@/i18n";

/** App-wide preferences: interface language and appearance. Both apply immediately and persist. */
export function GeneralSection() {
  const t = useT();
  return (
    <Section icon={Icons.settings} title={t("settings.general.title")}>
      <Field label={t("settings.general.language")} htmlFor="general-language" help={t("settings.general.languageHelp")}>
        <LanguageSwitch id="general-language" aria-describedby="general-language-help" />
      </Field>
      <Field label={t("settings.general.appearance")} htmlFor="general-appearance" help={t("settings.general.appearanceHelp")}>
        <ThemeSwitch variant="labeled" id="general-appearance" aria-describedby="general-appearance-help" />
      </Field>
    </Section>
  );
}
