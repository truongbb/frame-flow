import { RadioGroup as RadioGroupPrimitive } from "radix-ui";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useT, type MessageKey } from "@/i18n";
import { useTheme, type ThemeChoice } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { Icons, type LucideIcon } from "./icons";

const OPTIONS: ReadonlyArray<{ value: ThemeChoice; label: MessageKey; icon: LucideIcon }> = [
  { value: "system", label: "shell.themeSystem", icon: Icons.themeSystem },
  { value: "light", label: "shell.themeLight", icon: Icons.themeLight },
  { value: "dark", label: "shell.themeDark", icon: Icons.themeDark },
];

// Keyed on aria-checked, not data-state: in the icons variant each item is a TooltipTrigger, whose data-state overwrites the radio's.
const ITEM = "inline-flex items-center justify-center gap-1.5 rounded-sm text-muted-strong transition outline-none hover:text-text-strong focus-visible:ring-2 focus-visible:ring-accent/40 aria-checked:bg-surface aria-checked:text-accent-strong aria-checked:shadow-sm [&_svg]:size-4 [&_svg]:shrink-0";

/** System / light / dark choice bound to the theme store. `icons` shows icon-only items with tooltips; `labeled` fills the row with equal segments. */
export function ThemeSwitch({ variant = "icons", id, "aria-describedby": describedBy }: { variant?: "icons" | "labeled"; id?: string; "aria-describedby"?: string }) {
  const t = useT();
  const choice = useTheme((s) => s.choice);
  const setChoice = useTheme((s) => s.setChoice);
  return (
    <RadioGroupPrimitive.Root
      data-slot="theme-switch"
      id={id}
      aria-describedby={describedBy}
      data-variant={variant}
      aria-label={t("shell.appearance")}
      orientation="horizontal"
      value={choice}
      onValueChange={(value) => setChoice(value as ThemeChoice)}
      className={cn("items-center gap-0.5 rounded-md border border-border bg-surface-2 p-0.5", variant === "labeled" ? "grid w-full grid-cols-3" : "inline-flex")}
    >
      {OPTIONS.map(({ value, label, icon: Icon }) => variant === "icons" ? (
        <Tooltip key={value}>
          <TooltipTrigger asChild>
            <RadioGroupPrimitive.Item data-slot="theme-switch-item" value={value} aria-label={t(label)} className={cn(ITEM, "size-7")}>
              <Icon aria-hidden="true" />
            </RadioGroupPrimitive.Item>
          </TooltipTrigger>
          <TooltipContent>{t(label)}</TooltipContent>
        </Tooltip>
      ) : (
        <RadioGroupPrimitive.Item key={value} data-slot="theme-switch-item" value={value} className={cn(ITEM, "h-7 px-2.5 text-sm font-medium")}>
          <Icon aria-hidden="true" />
          {t(label)}
        </RadioGroupPrimitive.Item>
      ))}
    </RadioGroupPrimitive.Root>
  );
}
