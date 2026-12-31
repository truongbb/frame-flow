import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { LanguageSwitch } from "@/components/app/LanguageSwitch";
import { Section } from "@/components/app/Section";
import { ThemeSwitch } from "@/components/app/ThemeSwitch";
import { Switch } from "@/components/ui/switch";
import { useNotifyAttention } from "@/features/jobs/attention-settings";
import { useT } from "@/i18n";

/** App-wide preferences: interface language, appearance and notifications. Each applies immediately and persists. */
export function GeneralSection() {
  const t = useT();
  const notifyAttention = useNotifyAttention((s) => s.enabled);
  const setNotifyAttention = useNotifyAttention((s) => s.setEnabled);
  return (
    <Section icon={Icons.settings} title={t("settings.general.title")}>
      <Field label={t("settings.general.language")} htmlFor="general-language" help={t("settings.general.languageHelp")}>
        <LanguageSwitch id="general-language" aria-describedby="general-language-help" />
      </Field>
      <Field label={t("settings.general.appearance")} htmlFor="general-appearance" help={t("settings.general.appearanceHelp")}>
        <ThemeSwitch variant="labeled" id="general-appearance" aria-describedby="general-appearance-help" />
      </Field>
      <Field label={t("settings.general.notifyAttention")} htmlFor="general-notify-attention" help={t("settings.general.notifyAttentionHelp")}>
        <Switch id="general-notify-attention" checked={notifyAttention} onCheckedChange={setNotifyAttention} aria-describedby="general-notify-attention-help" />
      </Field>
    </Section>
  );
}
